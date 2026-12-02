"""Workers assíncronos (QThread) para download SEFAZ, consulta por chave e organização local."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .certificado import CertificadoA1
from .config import UF_TO_CODE
from .organizer import OrganizeResult, organizar_pasta_xml
from .sefaz_client import DistDFeResponse, DocZipItem, SefazClient, SefazClientError
from .storage import FiscalStorage
from .xml_processor import parse_xml_document, save_xml_organized


# Limites oficiais da SEFAZ (NT 2014.002): máximo de 20 consultas pontuais/hora
MAX_CONS_CH_PER_HOUR = 18
MAX_AUTO_CONS_CH_BATCH = 5


@dataclass
class EmpresaTarget:
    """Alvo de download (empresa + certificado A1 + UF + ambiente)."""

    certificado: CertificadoA1
    uf: str
    ambiente: int
    nome: str = ""


class DownloadWorker(QThread):
    """Executa download em lote via NFeDistribuicaoDFe e CTeDistribuicaoDFe respeitando limites SEFAZ."""

    log_msg = Signal(str, str)       # (nivel: INFO|OK|WARN|ERR, mensagem)
    progress_info = Signal(str)      # texto curto de status
    nsu_updated = Signal()           # notifica atualização de NSU/catálogo
    finished_summary = Signal(dict)  # estatísticas da execução

    def __init__(
        self,
        certificado: Optional[CertificadoA1] = None,
        storage: Optional[FiscalStorage] = None,
        output_dir: str | Path = "",
        uf: str = "SP",
        ambiente: int = 1,
        baixar_nfe: bool = True,
        baixar_cte: bool = True,
        auto_manifestar: bool = True,
        manifest_evento: str = "210210",
        ignorar_cooldown: bool = False,
        competencias_filtro: Optional[set[str]] = None,
        estrutura_pastas: str = "tipo_mes",
        max_lotes: int = 500,
        targets: Optional[list[EmpresaTarget]] = None,
    ) -> None:
        super().__init__()
        assert storage is not None
        if targets:
            self.targets = targets
        elif certificado is not None:
            self.targets = [
                EmpresaTarget(certificado=certificado, uf=uf, ambiente=ambiente, nome=certificado.titular)
            ]
        else:
            self.targets = []
        self.storage = storage
        self.output_dir = Path(output_dir)
        self.baixar_nfe = baixar_nfe
        self.baixar_cte = baixar_cte
        self.auto_manifestar = auto_manifestar
        self.manifest_evento = manifest_evento
        self.ignorar_cooldown = ignorar_cooldown
        self.competencias_filtro = competencias_filtro or set()
        self.estrutura_pastas = estrutura_pastas
        self.max_lotes = max_lotes
        self._stop_requested = False

    def _matches_competencia(self, dh_emi: str) -> bool:
        if not self.competencias_filtro:
            return True
        if not dh_emi or len(dh_emi) < 7:
            return True
        return dh_emi[:7] in self.competencias_filtro

    def request_stop(self) -> None:
        self._stop_requested = True

    def run(self) -> None:
        summary = {
            "Empresas": len(self.targets),
            "NFe_Entrada": 0,
            "NFe_Saida": 0,
            "NFCe_Saida": 0,
            "CTe": 0,
            "Eventos": 0,
            "Resumos": 0,
            "Manifestacoes": 0,
            "Erros": 0,
        }
        if not self.targets:
            self.log_msg.emit("ERR", "Nenhuma empresa/certificado selecionado para download.")
            self.finished_summary.emit(summary)
            return

        total_emp = len(self.targets)
        for emp_idx, target in enumerate(self.targets, start=1):
            if self._stop_requested:
                break
            cert = target.certificado
            cnpj = cert.documento
            nome = target.nome or cert.titular or cnpj
            if not cnpj:
                summary["Erros"] += 1
                self.log_msg.emit("ERR", f"[Empresa {emp_idx}/{total_emp}] Certificado {nome} sem CNPJ/CPF identificável.")
                continue

            self.log_msg.emit(
                "INFO",
                f"=== Empresa {emp_idx}/{total_emp}: {nome} (CNPJ {cnpj} | UF={target.uf} | Amb={target.ambiente}) ===",
            )
            client = SefazClient(cert)
            uf_code = UF_TO_CODE.get(target.uf.upper(), "35")

            if self.baixar_nfe and not self._stop_requested:
                self._run_dist_loop(
                    client, cnpj, uf_code, target.ambiente, servico="nfe", summary=summary, prefix=f"[{cnpj}] "
                )

            if self.baixar_cte and not self._stop_requested:
                self._run_dist_loop(
                    client, cnpj, uf_code, target.ambiente, servico="cte", summary=summary, prefix=f"[{cnpj}] "
                )

        self.progress_info.emit("Concluído")
        self.finished_summary.emit(summary)

    def _process_doczip_item(
        self,
        item: DocZipItem,
        client: SefazClient,
        cnpj: str,
        ambiente: int,
        servico: str,
        summary: dict[str, int],
        prefix: str,
        chaves_manifestadas: list[str],
        allow_manifest: bool = True,
    ) -> None:
        parsed = parse_xml_document(item.xml_bytes, empresa_cnpj=cnpj, schema=item.schema)
        if not self._matches_competencia(parsed.dh_emi):
            return
        saved_path = save_xml_organized(
            item.xml_bytes, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas
        )
        self.storage.upsert_documento(
            parsed=parsed,
            arquivo_path=saved_path,
            empresa_cnpj=cnpj,
            ambiente=ambiente,
            nsu=item.nsu,
            xml_bytes=item.xml_bytes,
        )
        if parsed.categoria in summary:
            summary[parsed.categoria] += 1

        if (
            allow_manifest
            and servico == "nfe"
            and parsed.resumo_apenas
            and parsed.tipo_doc == "Resumo"
            and len(parsed.chave) == 44
            and self.auto_manifestar
            and not self.storage.has_full_xml(parsed.chave)
        ):
            try:
                evt_resp = client.enviar_manifestacao(
                    cnpj_ou_cpf=cnpj,
                    ch_nfe=parsed.chave,
                    tp_evento=self.manifest_evento,
                    ambiente=ambiente,
                )
                if evt_resp.c_stat_evento in ("135", "136", "573"):
                    summary["Manifestacoes"] += 1
                    self.storage.mark_manifestado(parsed.chave, self.manifest_evento)
                    if parsed.chave not in chaves_manifestadas:
                        chaves_manifestadas.append(parsed.chave)
                    self.log_msg.emit(
                        "OK",
                        f"{prefix}[Manifestação {self.manifest_evento}] Chave {parsed.chave}: cStat={evt_resp.c_stat_evento} ({evt_resp.x_motivo_evento})",
                    )
                else:
                    self.log_msg.emit(
                        "WARN",
                        f"{prefix}[Manifestação] Chave {parsed.chave}: cStat={evt_resp.c_stat_evento} ({evt_resp.x_motivo_evento})",
                    )
            except Exception as m_exc:
                summary["Erros"] += 1
                self.log_msg.emit("ERR", f"{prefix}[Manifestação] Erro em {parsed.chave}: {m_exc}")

    def _run_dist_sweep(
        self,
        client: SefazClient,
        cnpj: str,
        uf_code: str,
        ambiente: int,
        servico: str,
        summary: dict[str, int],
        prefix: str,
        chaves_manifestadas: list[str],
        max_lotes: int,
        allow_manifest: bool = True,
        apply_cooldown_on_end: bool = True,
    ) -> tuple[bool, str]:
        """Executa varredura paginada por ultNSU. Retorna (hit_656, ult_nsu_atual)."""
        label = "NF-e" if servico == "nfe" else "CT-e"
        state = self.storage.get_nsu_state(cnpj, ambiente, servico)
        ult_nsu = state["ult_nsu"]
        hit_656 = False

        for lote_idx in range(1, max_lotes + 1):
            if self._stop_requested:
                self.log_msg.emit("WARN", f"{prefix}[{label}] Execução interrompida pelo usuário.")
                break

            self.progress_info.emit(f"{prefix}Consultando {label} - Lote {lote_idx} (NSU {ult_nsu})...")
            try:
                if servico == "nfe":
                    resp: DistDFeResponse = client.consultar_nfe_dist(
                        cnpj_ou_cpf=cnpj,
                        c_uf_autor=uf_code,
                        ambiente=ambiente,
                        ult_nsu=ult_nsu,
                    )
                else:
                    resp = client.consultar_cte_dist(
                        cnpj_ou_cpf=cnpj,
                        c_uf_autor=uf_code,
                        ambiente=ambiente,
                        ult_nsu=ult_nsu,
                    )
                self.storage.record_sefaz_query(cnpj, ambiente, servico, "distNSU")
            except SefazClientError as exc:
                summary["Erros"] += 1
                self.log_msg.emit("ERR", f"{prefix}[{label}] Falha na chamada SEFAZ: {exc}")
                break

            self.log_msg.emit(
                "INFO",
                f"{prefix}[{label}] Lote {lote_idx}: cStat={resp.c_stat} ({resp.x_motivo}) | ultNSU={resp.ult_nsu} | maxNSU={resp.max_nsu} | docs={len(resp.documentos)}",
            )

            if resp.c_stat == "656":
                hit_656 = True
                self.storage.update_nsu_state(
                    cnpj, ambiente, servico, ult_nsu, resp.max_nsu or ult_nsu, cooldown_minutes=65
                )
                self.log_msg.emit(
                    "WARN",
                    f"{prefix}[{label}] cStat 656 (Consumo Indevido). Cooldown de 65 minutos ativado.",
                )
                self.nsu_updated.emit()
                break

            if resp.c_stat == "137":
                new_ult = resp.ult_nsu or ult_nsu
                new_max = resp.max_nsu or new_ult
                cd = 60 if apply_cooldown_on_end else 0
                self.storage.update_nsu_state(cnpj, ambiente, servico, new_ult, new_max, cooldown_minutes=cd)
                self.log_msg.emit("INFO", f"{prefix}[{label}] Nenhum documento novo disponível (cStat 137).")
                self.nsu_updated.emit()
                break

            if resp.c_stat != "138":
                summary["Erros"] += 1
                self.log_msg.emit("ERR", f"{prefix}[{label}] Retorno não esperado: cStat={resp.c_stat} - {resp.x_motivo}")
                break

            for item in resp.documentos:
                try:
                    self._process_doczip_item(
                        item=item,
                        client=client,
                        cnpj=cnpj,
                        ambiente=ambiente,
                        servico=servico,
                        summary=summary,
                        prefix=prefix,
                        chaves_manifestadas=chaves_manifestadas,
                        allow_manifest=allow_manifest,
                    )
                except Exception as p_exc:
                    summary["Erros"] += 1
                    self.log_msg.emit("ERR", f"{prefix}[{label}] Erro ao processar docZip NSU={item.nsu}: {p_exc}")

            ult_nsu = resp.ult_nsu or ult_nsu
            max_nsu = resp.max_nsu or ult_nsu
            alcancou_fim = int(ult_nsu or "0") >= int(max_nsu or "0")
            cd_mins = (
                60 if (alcancou_fim and apply_cooldown_on_end and (not allow_manifest or not chaves_manifestadas)) else 0
            )
            self.storage.update_nsu_state(cnpj, ambiente, servico, ult_nsu, max_nsu, cooldown_minutes=cd_mins)
            self.nsu_updated.emit()

            if alcancou_fim:
                self.log_msg.emit("OK", f"{prefix}[{label}] Sincronização concluída até maxNSU={max_nsu}.")
                break

            # Pausa leve entre lotes para evitar rajada excessiva
            time.sleep(0.25)

        return hit_656, ult_nsu

    def _run_dist_loop(
        self,
        client: SefazClient,
        cnpj: str,
        uf_code: str,
        ambiente: int,
        servico: str,
        summary: dict[str, int],
        prefix: str = "",
    ) -> None:
        label = "NF-e" if servico == "nfe" else "CT-e"
        if not self.ignorar_cooldown:
            rem = self.storage.get_remaining_cooldown_seconds(cnpj, ambiente, servico)
            if rem > 0:
                mins = max(1, rem // 60)
                self.log_msg.emit(
                    "WARN",
                    f"{prefix}[{label}] Cooldown ativo da SEFAZ (~{mins} min restantes) para evitar erro 656 Consumo Indevido.",
                )
                return

        state = self.storage.get_nsu_state(cnpj, ambiente, servico)
        chaves_manifestadas: list[str] = []

        self.log_msg.emit(
            "INFO",
            f"{prefix}[{label}] Iniciando consulta DistDFe a partir do NSU {state['ult_nsu']} (UF={uf_code}, Amb={ambiente})...",
        )

        hit_656, _ = self._run_dist_sweep(
            client=client,
            cnpj=cnpj,
            uf_code=uf_code,
            ambiente=ambiente,
            servico=servico,
            summary=summary,
            prefix=prefix,
            chaves_manifestadas=chaves_manifestadas,
            max_lotes=self.max_lotes,
            allow_manifest=True,
            apply_cooldown_on_end=True,
        )

        # Após manifestar resNFe, a SEFAZ disponibiliza os XMLs completos em novos NSUs via distNSU!
        if servico == "nfe" and chaves_manifestadas and not hit_656 and not self._stop_requested:
            self.log_msg.emit(
                "INFO",
                f"{prefix}[NF-e] Aguardando 3s para buscar via distNSU (em lote) os XMLs liberados após manifestação...",
            )
            time.sleep(3.0)
            hit_656_2, _ = self._run_dist_sweep(
                client=client,
                cnpj=cnpj,
                uf_code=uf_code,
                ambiente=ambiente,
                servico="nfe",
                summary=summary,
                prefix=prefix,
                chaves_manifestadas=chaves_manifestadas,
                max_lotes=15,
                allow_manifest=False,
                apply_cooldown_on_end=True,
            )

            # Apenas para poucas notas pendentes (<= MAX_AUTO_CONS_CH_BATCH) e dentro do limite de 18/h
            if not hit_656_2 and not self._stop_requested:
                pendentes = [ch for ch in chaves_manifestadas if not self.storage.has_full_xml(ch)]
                if 1 <= len(pendentes) <= MAX_AUTO_CONS_CH_BATCH:
                    recent_cnt, wait_sec = self.storage.count_recent_queries(cnpj, ambiente, "nfe", "consCh")
                    quota = max(0, MAX_CONS_CH_PER_HOUR - recent_cnt)
                    if quota <= 0:
                        mins = max(1, wait_sec // 60)
                        self.log_msg.emit(
                            "WARN",
                            f"{prefix}[NF-e] Limite preventivo de {MAX_CONS_CH_PER_HOUR} consultas/hora por chave atingido (~{mins} min para liberar).",
                        )
                    else:
                        for ch in pendentes[:quota]:
                            if self._stop_requested:
                                break
                            try:
                                d_resp = client.consultar_nfe_dist(
                                    cnpj_ou_cpf=cnpj,
                                    c_uf_autor=uf_code,
                                    ambiente=ambiente,
                                    ch_nfe=ch,
                                )
                                self.storage.record_sefaz_query(cnpj, ambiente, "nfe", "consCh")
                                if d_resp.c_stat == "656":
                                    self.storage.set_cooldown(cnpj, ambiente, "nfe", 65)
                                    self.log_msg.emit(
                                        "WARN",
                                        f"{prefix}[NF-e] cStat 656 ao consultar chave {ch}. Interrompendo consultas pontuais (cooldown 65 min).",
                                    )
                                    self.nsu_updated.emit()
                                    break
                                if d_resp.c_stat == "138":
                                    for doc in d_resp.documentos:
                                        parsed = parse_xml_document(doc.xml_bytes, empresa_cnpj=cnpj, schema=doc.schema)
                                        if not parsed.resumo_apenas and self._matches_competencia(parsed.dh_emi):
                                            saved_path = save_xml_organized(
                                                doc.xml_bytes, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas
                                            )
                                            self.storage.upsert_documento(
                                                parsed=parsed,
                                                arquivo_path=saved_path,
                                                empresa_cnpj=cnpj,
                                                ambiente=ambiente,
                                                nsu=doc.nsu,
                                                manifestado=True,
                                                manifesto_evento=self.manifest_evento,
                                                xml_bytes=doc.xml_bytes,
                                            )
                                            if parsed.categoria in summary:
                                                summary[parsed.categoria] += 1
                                            self.log_msg.emit("OK", f"{prefix}[NF-e Completa] Baixada chave {ch} ({parsed.categoria})")
                            except Exception as exc:
                                self.log_msg.emit("WARN", f"{prefix}[NF-e Completa] Falha ao reconsultar {ch}: {exc}")
                            time.sleep(0.35)
                elif len(pendentes) > MAX_AUTO_CONS_CH_BATCH:
                    self.log_msg.emit(
                        "INFO",
                        f"{prefix}[NF-e] {len(pendentes)} nota(s) manifestada(s) aguardam processamento na fila da SEFAZ e virão em lote via distNSU na próxima sincronização (respeitando o limite de 20 consultas/h por chave).",
                    )
            self.nsu_updated.emit()


class KeyQueryWorker(QThread):
    """Consulta pontual de chaves (NF-e / CT-e) com controle do limite de 20 consultas/hora da SEFAZ."""

    log_msg = Signal(str, str)
    key_result = Signal(dict)
    finished_all = Signal()

    def __init__(
        self,
        certificado: CertificadoA1,
        storage: FiscalStorage,
        output_dir: str | Path,
        uf: str,
        ambiente: int,
        chaves: list[str],
        auto_manifestar: bool = True,
        estrutura_pastas: str = "tipo_mes",
    ) -> None:
        super().__init__()
        self.certificado = certificado
        self.storage = storage
        self.output_dir = Path(output_dir)
        self.uf_code = UF_TO_CODE.get(uf.upper(), "35")
        self.ambiente = ambiente
        self.chaves = chaves
        self.auto_manifestar = auto_manifestar
        self.estrutura_pastas = estrutura_pastas
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True

    def _can_query_key(self, cnpj: str, servico: str, ch: str) -> bool:
        rem_cd = self.storage.get_remaining_cooldown_seconds(cnpj, self.ambiente, servico)
        if rem_cd > 0:
            mins = max(1, rem_cd // 60)
            msg = f"Cooldown SEFAZ ativo (~{mins} min restantes)."
            self.log_msg.emit("WARN", f"[Limite SEFAZ] {ch}: {msg}")
            self.key_result.emit({"chave": ch, "tipo": servico.upper(), "status": "Cooldown", "detalhe": msg})
            return False

        recent_cnt, wait_sec = self.storage.count_recent_queries(cnpj, self.ambiente, servico, "consCh")
        if recent_cnt >= MAX_CONS_CH_PER_HOUR:
            mins = max(1, wait_sec // 60)
            msg = f"Limite preventivo de {MAX_CONS_CH_PER_HOUR} consultas/hora atingido (aguarde ~{mins} min)."
            self.log_msg.emit("WARN", f"[Limite SEFAZ] {msg}")
            self.key_result.emit({"chave": ch, "tipo": servico.upper(), "status": "Limite 20/h", "detalhe": msg})
            return False
        return True

    def run(self) -> None:
        cnpj = self.certificado.documento
        client = SefazClient(self.certificado)

        for idx, ch in enumerate(self.chaves, start=1):
            if self._stop:
                break
            modelo = ch[20:22] if len(ch) == 44 else ""
            servico = "cte" if modelo in ("57", "67") else "nfe"
            if not self._can_query_key(cnpj, servico, ch):
                break

            hit_656 = self._query_cte(client, cnpj, ch, idx) if servico == "cte" else self._query_nfe(client, cnpj, ch, idx)
            if hit_656:
                break
            time.sleep(0.35)

        self.finished_all.emit()

    def _query_cte(self, client: SefazClient, cnpj: str, ch: str, idx: int) -> bool:
        try:
            resp = client.consultar_cte_dist(
                cnpj_ou_cpf=cnpj,
                c_uf_autor=self.uf_code,
                ambiente=self.ambiente,
                ch_cte=ch,
            )
            self.storage.record_sefaz_query(cnpj, self.ambiente, "cte", "consCh")
            if resp.c_stat == "656":
                self.storage.set_cooldown(cnpj, self.ambiente, "cte", 65)
                self.log_msg.emit("WARN", f"[{idx}/{len(self.chaves)}] CT-e {ch}: cStat=656 Consumo Indevido. Cooldown 65 min.")
                self.key_result.emit({"chave": ch, "tipo": "CT-e", "status": "cStat 656", "detalhe": resp.x_motivo})
                return True
            if resp.c_stat == "138" and resp.documentos:
                for doc in resp.documentos:
                    parsed = parse_xml_document(doc.xml_bytes, empresa_cnpj=cnpj, schema=doc.schema)
                    saved = save_xml_organized(
                        doc.xml_bytes, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas
                    )
                    self.storage.upsert_documento(parsed, saved, cnpj, self.ambiente, nsu=doc.nsu, xml_bytes=doc.xml_bytes)
                self.log_msg.emit("OK", f"[{idx}/{len(self.chaves)}] CT-e {ch} baixado com sucesso.")
                self.key_result.emit({"chave": ch, "tipo": "CT-e", "status": "Baixado", "detalhe": resp.x_motivo})
            else:
                self.log_msg.emit("WARN", f"[{idx}/{len(self.chaves)}] CT-e {ch}: cStat={resp.c_stat} ({resp.x_motivo})")
                self.key_result.emit({"chave": ch, "tipo": "CT-e", "status": f"cStat {resp.c_stat}", "detalhe": resp.x_motivo})
        except Exception as exc:
            self.log_msg.emit("ERR", f"Erro CT-e {ch}: {exc}")
            self.key_result.emit({"chave": ch, "tipo": "CT-e", "status": "Erro", "detalhe": str(exc)})
        return False

    def _query_nfe(self, client: SefazClient, cnpj: str, ch: str, idx: int) -> bool:
        try:
            resp = client.consultar_nfe_dist(
                cnpj_ou_cpf=cnpj,
                c_uf_autor=self.uf_code,
                ambiente=self.ambiente,
                ch_nfe=ch,
            )
            self.storage.record_sefaz_query(cnpj, self.ambiente, "nfe", "consCh")
            if resp.c_stat == "656":
                self.storage.set_cooldown(cnpj, self.ambiente, "nfe", 65)
                self.log_msg.emit("WARN", f"[{idx}/{len(self.chaves)}] NF-e {ch}: cStat=656 Consumo Indevido. Cooldown 65 min.")
                self.key_result.emit({"chave": ch, "tipo": "NF-e", "status": "cStat 656", "detalhe": resp.x_motivo})
                return True

            if resp.c_stat == "138" and resp.documentos:
                got_full = False
                for doc in resp.documentos:
                    parsed = parse_xml_document(doc.xml_bytes, empresa_cnpj=cnpj, schema=doc.schema)
                    saved = save_xml_organized(
                        doc.xml_bytes, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas
                    )
                    self.storage.upsert_documento(parsed, saved, cnpj, self.ambiente, nsu=doc.nsu, xml_bytes=doc.xml_bytes)
                    if not parsed.resumo_apenas:
                        got_full = True

                if not got_full and self.auto_manifestar:
                    evt = client.enviar_manifestacao(cnpj, ch, "210210", self.ambiente)
                    if evt.c_stat_evento in ("135", "136", "573"):
                        self.storage.mark_manifestado(ch, "210210")
                        recent_cnt, _ = self.storage.count_recent_queries(cnpj, self.ambiente, "nfe", "consCh")
                        if recent_cnt < MAX_CONS_CH_PER_HOUR:
                            time.sleep(1.5)
                            resp2 = client.consultar_nfe_dist(cnpj, self.uf_code, self.ambiente, ch_nfe=ch)
                            self.storage.record_sefaz_query(cnpj, self.ambiente, "nfe", "consCh")
                            if resp2.c_stat == "656":
                                self.storage.set_cooldown(cnpj, self.ambiente, "nfe", 65)
                                self.key_result.emit({"chave": ch, "tipo": "NF-e", "status": "cStat 656", "detalhe": resp2.x_motivo})
                                return True
                            if resp2.c_stat == "138":
                                for doc in resp2.documentos:
                                    parsed = parse_xml_document(doc.xml_bytes, empresa_cnpj=cnpj, schema=doc.schema)
                                    if not parsed.resumo_apenas:
                                        saved = save_xml_organized(
                                            doc.xml_bytes, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas
                                        )
                                        self.storage.upsert_documento(
                                            parsed, saved, cnpj, self.ambiente, nsu=doc.nsu, manifestado=True, manifesto_evento="210210", xml_bytes=doc.xml_bytes
                                        )
                                        got_full = True

                status_txt = "XML Completo Baixado" if got_full else "Resumo (Manifestado)"
                self.log_msg.emit("OK", f"[{idx}/{len(self.chaves)}] NF-e {ch}: {status_txt}")
                self.key_result.emit({"chave": ch, "tipo": "NF-e", "status": status_txt, "detalhe": resp.x_motivo})
                return False

            # Regra SEFAZ cStat 641: NF-e Saída emitida pelo próprio CNPJ sem autXML
            if resp.c_stat == "641":
                prot = client.consultar_protocolo_nfe(ch_nfe=ch, ambiente=self.ambiente)
                msg = (
                    f"cStat 641 (Emitente próprio - DistDFe bloqueia XML de saída sem <autXML>). "
                    f"Protocolo SEFAZ UF: {prot.c_stat} ({prot.x_motivo}) | nProt={prot.n_prot}"
                )
                self.log_msg.emit("WARN", f"[{idx}/{len(self.chaves)}] NF-e {ch}: {msg}")
                self.key_result.emit({"chave": ch, "tipo": "NF-e Saída", "status": f"cStat 641 (Prot {prot.c_stat})", "detalhe": msg})
                return False

            self.log_msg.emit("WARN", f"[{idx}/{len(self.chaves)}] NF-e {ch}: cStat={resp.c_stat} ({resp.x_motivo})")
            self.key_result.emit({"chave": ch, "tipo": "NF-e", "status": f"cStat {resp.c_stat}", "detalhe": resp.x_motivo})
        except Exception as exc:
            self.log_msg.emit("ERR", f"Erro NF-e {ch}: {exc}")
            self.key_result.emit({"chave": ch, "tipo": "NF-e", "status": "Erro", "detalhe": str(exc)})
        return False


class OrganizeWorker(QThread):
    """Organiza uma pasta local de XMLs e concilia com planilhas Entradas/Saídas."""

    progress = Signal(int, int, str)
    finished_result = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        source_dir: str,
        output_dir: str,
        empresa_cnpj: str,
        storage: Optional[FiscalStorage],
        ambiente: int,
        planilha_entradas: str = "",
        planilha_saidas: str = "",
        estrutura_pastas: str = "tipo_mes",
    ) -> None:
        super().__init__()
        self.source_dir = source_dir
        self.output_dir = output_dir
        self.empresa_cnpj = empresa_cnpj
        self.storage = storage
        self.ambiente = ambiente
        self.planilha_entradas = planilha_entradas
        self.planilha_saidas = planilha_saidas
        self.estrutura_pastas = estrutura_pastas

    def run(self) -> None:
        try:
            res: OrganizeResult = organizar_pasta_xml(
                source_dir=self.source_dir,
                output_dir=self.output_dir,
                empresa_cnpj=self.empresa_cnpj,
                storage=self.storage,
                ambiente=self.ambiente,
                planilha_entradas=self.planilha_entradas or None,
                planilha_saidas=self.planilha_saidas or None,
                estrutura_pastas=self.estrutura_pastas,
                progress_cb=lambda cur, tot, name: self.progress.emit(cur, tot, name),
            )
            self.finished_result.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))
