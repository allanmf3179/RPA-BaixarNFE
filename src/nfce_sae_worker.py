from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

from .chaves import RE_CHAVE
from .config import (
    SAE_INTERVALO_INICIAL_SEG,
    SAE_INTERVALO_TETO_SEG,
    SAE_MAX_656_SEGUIDOS,
    SAE_MAX_DIAS,
    SAE_MAX_FALHAS_COMUNICACAO_SEGUIDAS,
    SAE_RECUO_MINUTOS,
    SAE_SOBREPOSICAO_DIAS,
    SAE_TENTATIVAS_REDE,
)
from .sae_client import DownloadResponse, ListagemResponse, SaeClient
from .sae_montagem import montar_nfe_proc, montar_proc_evento
from .sefaz_client import SefazClientError
from .storage import FiscalStorage
from .workers import EmpresaTarget
from .xml_processor import parse_xml_document, save_xml_organized

TZ_BRASILIA = timezone(timedelta(hours=-3))
_FORMATO_DH = "%Y-%m-%dT%H:%M"
ROTA_SAE = "sae"
# Defeito de montagem da requisição: encerra a execução e registra a resposta completa.
CSTAT_DEFEITO_REQUISICAO = frozenset({"215", "587", "588", "404", "402", "102", "103", "201", "202"})
_CSTAT_SUCESSO = frozenset({"100", "101", "107", "200"})
# Uma execução do SAE por processo: o limite de cadência é por IP, e duas em paralelo o dobrariam.
_TRAVA_EXECUCAO = threading.Lock()


def _agora() -> datetime:
    return datetime.now(TZ_BRASILIA)


def calcular_inicio(cursor: str, agora: datetime) -> str:
    """Início da listagem: o maior entre `agora - 99 dias` e `cursor - 3 dias`."""
    limite = agora - timedelta(days=SAE_MAX_DIAS)
    inicio = limite
    if cursor:
        try:
            salvo = datetime.strptime(cursor[:16], _FORMATO_DH).replace(tzinfo=agora.tzinfo)
            inicio = max(limite, salvo - timedelta(days=SAE_SOBREPOSICAO_DIAS))
        except ValueError:
            inicio = limite
    return inicio.strftime(_FORMATO_DH)


class NfceSaeWorker(QThread):
    """Lista as NFC-e de SP no SAE-NFC-e, enfileira as chaves e baixa os XMLs."""

    log_msg = Signal(str, str)       # (nivel: INFO|OK|WARN|ERR, mensagem)
    progress_info = Signal(str)      # texto curto de status
    fila_atualizada = Signal()       # a fila mudou (enfileirou ou baixou chaves)
    finished_summary = Signal(dict)  # estatísticas da execução

    def __init__(
        self,
        targets: list[EmpresaTarget],
        storage: FiscalStorage,
        output_dir: str | Path,
        modo: str = "listar_e_baixar",
        estrutura_pastas: str = "tipo_mes",
    ) -> None:
        super().__init__()
        self.targets = targets
        self.storage = storage
        self.output_dir = Path(output_dir)
        self.modo = modo
        self.estrutura_pastas = estrutura_pastas
        self._stop_requested = False
        self._encerrar = False  # a execução inteira deve parar (656 repetido, parada na espera, defeito)
        self._seguidos_656 = 0
        self._falhas_comunicacao = 0  # chamadas seguidas que esgotaram as tentativas por comunicação
        self._esgotou_rede = False    # a última chamada esgotou as tentativas por comunicação
        self._ja_chamou = False
        self.summary: dict[str, int] = {
            "Empresas": 0,
            "Listadas": 0,
            "Enfileiradas": 0,
            "NFCe_Saida": 0,
            "Eventos": 0,
            "Fora_Prazo": 0,
            "Erros": 0,
        }

    def request_stop(self) -> None:
        self._stop_requested = True

    # ---- execução ----
    def run(self) -> None:
        adquiriu = _TRAVA_EXECUCAO.acquire(blocking=False)
        try:
            if not adquiriu:
                self.log_msg.emit("WARN", "Já existe uma execução do SAE em andamento.")
                return
            self._executar()
        except Exception as exc:  # sem isso o usuário veria "finalizado" com contadores parciais e nenhum erro
            self.summary["Erros"] += 1
            self.log_msg.emit("ERR", f"Erro inesperado na execução do SAE: {exc}")
        finally:
            if adquiriu:
                _TRAVA_EXECUCAO.release()
            self.finished_summary.emit(self.summary)

    def _executar(self) -> None:
        if self._cooldown_ativo():
            return
        total = len(self.targets)
        for idx, target in enumerate(self.targets, start=1):
            if self._stop_requested:
                self.log_msg.emit("WARN", "Execução interrompida pelo usuário.")
                return
            nome = target.nome or target.certificado.documento
            prefix = f"[Empresa {idx}/{total}] {nome}: "
            if target.uf.upper() != "SP":
                self.log_msg.emit("INFO", f"{prefix}pulada, o SAE-NFC-e atende só empresas de SP (UF {target.uf}).")
                continue
            if target.certificado.expirado:
                self.log_msg.emit("WARN", f"{prefix}pulada, certificado vencido.")
                continue

            self.summary["Empresas"] += 1
            cliente = SaeClient(target.certificado)
            if self.modo == "listar_e_baixar":
                resultado = self._listar(cliente, target, prefix)
                if resultado == "encerrar":
                    return
                if resultado == "pular_empresa":
                    continue
            self._baixar(cliente, target, prefix)
            if self._encerrar or self._stop_requested:
                return

    def _cooldown_ativo(self) -> bool:
        ate = self.storage.get_config("sae_cooldown_ate")
        if not ate:
            return False
        try:
            fim = datetime.fromisoformat(ate)
        except ValueError:
            return False
        if fim.tzinfo is None:
            fim = fim.replace(tzinfo=TZ_BRASILIA)
        restante = (fim - _agora()).total_seconds()
        if restante <= 0:
            return False
        minutos = int(-(-restante // 60))
        self.log_msg.emit(
            "WARN",
            f"[SAE] Pausa por consumo indevido ainda ativa: faltam {minutos} min. Tente de novo depois.",
        )
        return True

    def _esperar(self, segundos: float) -> bool:
        """Dorme em passos de até 1 s. Devolve False se a parada foi pedida."""
        restante = float(segundos)
        longa = restante >= 60
        while restante > 0:
            if self._stop_requested:
                return False
            if longa:
                minutos, resto = divmod(int(-(-restante // 1)), 60)
                self.progress_info.emit(f"Pausa por consumo indevido (656): {minutos:02d}:{resto:02d} restantes")
            passo = min(1.0, restante)
            time.sleep(passo)
            restante -= passo
        return not self._stop_requested

    def _chamar(self, fn: Callable[[], object]) -> Optional[object]:
        """Ponto único das chamadas ao SAE: cadência, falha de rede e recuo do 656.

        Devolve a resposta, ou None quando a falha de rede se esgotou (`self._esgotou_rede`) ou a
        execução deve parar (`self._encerrar`, ou parada pedida durante uma espera). Falhas de
        comunicação seguidas além do limite encerram a execução (disjuntor).
        """
        self._esgotou_rede = False
        if self._ja_chamou and not self._esperar(self._intervalo()):
            return None
        self._ja_chamou = True
        while True:
            resp = self._tentar_rede(fn)
            if resp is None:
                if not self._stop_requested:
                    self._esgotou_rede = True
                    self._falhas_comunicacao += 1
                    if self._falhas_comunicacao >= SAE_MAX_FALHAS_COMUNICACAO_SEGUIDAS:
                        self._encerrar = True
                        self.log_msg.emit("ERR", "Falhas de comunicação seguidas com a SEFAZ; execução encerrada.")
                return None
            self._falhas_comunicacao = 0  # qualquer resposta com cStat prova que a comunicação voltou
            if resp.c_stat != "656":
                if resp.c_stat in _CSTAT_SUCESSO:
                    self._seguidos_656 = 0
                    self.storage.set_config("sae_recuo_min", "0")
                return resp
            if not self._recuar_656():
                return None

    def _tentar_rede(self, fn: Callable[[], object]):
        for tentativa in range(1, SAE_TENTATIVAS_REDE + 1):
            try:
                return fn()
            except SefazClientError as exc:
                self.log_msg.emit(
                    "WARN", f"[SAE] Falha de comunicação (tentativa {tentativa}/{SAE_TENTATIVAS_REDE}): {exc}"
                )
                if tentativa < SAE_TENTATIVAS_REDE and not self._esperar(self._intervalo()):
                    return None
        return None

    def _recuar_656(self) -> bool:
        """Trata um 656: espera o recuo e devolve True para repetir a chamada; False encerra a execução."""
        self._seguidos_656 += 1
        try:
            atual = int(self.storage.get_config("sae_recuo_min", "0") or 0)
        except ValueError:
            atual = 0
        recuo = next((m for m in SAE_RECUO_MINUTOS if m > atual), SAE_RECUO_MINUTOS[-1])
        ate = (_agora() + timedelta(minutes=recuo)).isoformat()
        if self._seguidos_656 >= SAE_MAX_656_SEGUIDOS:
            self.storage.set_config("sae_cooldown_ate", ate)
            self._encerrar = True
            self.log_msg.emit(
                "ERR", f"[SAE] {self._seguidos_656} respostas 656 seguidas. Execução encerrada; nova tentativa só depois de {recuo} min."
            )
            return False
        novo_intervalo = min(SAE_INTERVALO_TETO_SEG, self._intervalo() * 1.5)
        self.storage.set_config("sae_recuo_min", str(recuo))
        self.storage.set_config("sae_intervalo_seg", str(novo_intervalo))
        self.storage.set_config("sae_cooldown_ate", ate)
        self.log_msg.emit(
            "WARN", f"[SAE] Consumo indevido (656). Pausa de {recuo} min; intervalo entre chamadas {novo_intervalo:g} s."
        )
        if not self._esperar(recuo * 60):
            self._encerrar = True
            self.log_msg.emit("WARN", "[SAE] Pausa do 656 interrompida pelo usuário. Execução encerrada.")
            return False
        self.storage.set_config("sae_cooldown_ate", "")
        return True

    # ---- fase de listagem ----
    def _listar(self, cliente: SaeClient, target: EmpresaTarget, prefix: str) -> str:
        """Lista e enfileira. Devolve "ok" (segue ao download), "pular_empresa" ou "encerrar" (para tudo)."""
        cnpj = target.certificado.documento
        ambiente = target.ambiente
        chave_cursor = f"sae_cursor:{cnpj}:{ambiente}"
        agora = _agora()
        inicio_execucao = agora.strftime(_FORMATO_DH)
        inicio = calcular_inicio(self.storage.get_config(chave_cursor), agora)
        refeita_104 = False

        while True:
            if self._stop_requested:
                self.log_msg.emit("WARN", f"{prefix}[Listagem] Interrompida pelo usuário.")
                return "encerrar"

            self.progress_info.emit(f"{prefix}listando a partir de {inicio}")
            resp = self._chamar(lambda: cliente.listar_chaves(ambiente, inicio))
            if resp is None:
                if self._esgotou_rede:
                    self.summary["Erros"] += 1
                    self.log_msg.emit("ERR", f"{prefix}[Listagem] Falha de comunicação esgotou as tentativas.")
                if self._encerrar or self._stop_requested:
                    return "encerrar"
                return "ok"
            assert isinstance(resp, ListagemResponse)
            c_stat = resp.c_stat

            if c_stat in ("100", "101"):
                self._enfileirar_pagina(resp, cnpj, ambiente, prefix)
                if c_stat == "100":
                    self.storage.set_config(chave_cursor, inicio_execucao)
                    self.log_msg.emit("OK", f"{prefix}[Listagem] Concluída.")
                    return "ok"
                proximo = resp.dh_emis_ult_nfce[:16]
                if not proximo or proximo <= inicio:
                    self.summary["Erros"] += 1
                    self.log_msg.emit(
                        "ERR",
                        f"{prefix}[Listagem] cStat 101 sem avanço de data ({proximo or 'vazia'} após {inicio}). "
                        "Listagem encerrada sem gravar cursor.",
                    )
                    return "ok"
                inicio = proximo
                continue
            if c_stat == "107":
                self.storage.set_config(chave_cursor, inicio_execucao)
                self.log_msg.emit("INFO", f"{prefix}[Listagem] Nenhuma NFC-e no período (cStat 107).")
                return "ok"
            if c_stat == "104":
                if refeita_104:
                    self.summary["Erros"] += 1
                    self.log_msg.emit("ERR", f"{prefix}[Listagem] cStat 104 de novo com 99 dias: {resp.x_motivo}")
                    return "ok"
                refeita_104 = True
                inicio = calcular_inicio("", agora)
                self.log_msg.emit("WARN", f"{prefix}[Listagem] Início além do limite (104). Refazendo com 99 dias.")
                continue
            if c_stat in ("282", "285"):
                self.log_msg.emit(
                    "WARN", f"{prefix}[Listagem] Problema no certificado (cStat {c_stat}: {resp.x_motivo}). Empresa pulada."
                )
                return "pular_empresa"
            if c_stat in ("108", "109"):
                self.log_msg.emit(
                    "WARN", f"[SAE] Serviço paralisado (cStat {c_stat}: {resp.x_motivo}). Execução encerrada."
                )
                return "encerrar"
            if c_stat in CSTAT_DEFEITO_REQUISICAO:
                self.summary["Erros"] += 1
                self.log_msg.emit(
                    "ERR",
                    f"{prefix}[Listagem] Defeito de montagem da requisição: cStat={c_stat} - {resp.x_motivo}. "
                    f"Execução encerrada. Resposta completa: {resp.raw_xml}",
                )
                return "encerrar"
            self.summary["Erros"] += 1
            self.log_msg.emit("ERR", f"{prefix}[Listagem] Retorno não esperado: cStat={c_stat} - {resp.x_motivo}")
            return "ok"

    def _enfileirar_pagina(self, resp: ListagemResponse, cnpj: str, ambiente: int, prefix: str) -> None:
        # dado remoto: só entra na fila (e depois na requisição e no nome de arquivo) chave bem formada
        validas = [c for c in resp.chaves if RE_CHAVE.fullmatch(c)]
        invalidas = len(resp.chaves) - len(validas)
        if invalidas:
            self.log_msg.emit(
                "WARN", f"{prefix}[Listagem] {invalidas} chave(s) da listagem ignorada(s) por formato inválido"
            )
        novas = [c for c in validas if not self.storage.has_full_xml(c)]
        entraram = self.storage.enfileirar(novas, cnpj, ambiente, "65", ROTA_SAE, "listagem")
        self.summary["Listadas"] += len(resp.chaves)
        self.summary["Enfileiradas"] += entraram
        self.log_msg.emit(
            "INFO", f"{prefix}[Listagem] {len(resp.chaves)} chave(s) listada(s), {entraram} enfileirada(s)."
        )
        self.fila_atualizada.emit()

    def _intervalo(self) -> float:
        try:
            return float(self.storage.get_config("sae_intervalo_seg", str(SAE_INTERVALO_INICIAL_SEG)))
        except ValueError:
            return SAE_INTERVALO_INICIAL_SEG

    # ---- fase de download ----
    def _baixar(self, cliente: SaeClient, target: EmpresaTarget, prefix: str) -> None:
        """Baixa os XMLs pendentes da empresa, em lotes, até esvaziar a fila ou a execução parar."""
        cnpj = target.certificado.documento
        ambiente = target.ambiente
        total = self.storage.contar_fila(ROTA_SAE, cnpj)["pendente"]
        posicao = 0
        while True:
            chaves = self.storage.proximas_pendentes(ROTA_SAE, cnpj, ambiente, limite=200)
            if not chaves:
                return
            for chave in chaves:
                if self._stop_requested:
                    self.log_msg.emit("WARN", f"{prefix}[Download] Interrompido pelo usuário.")
                    return
                posicao += 1
                self.progress_info.emit(f"{prefix}{posicao}/{total} {chave}")
                resp = self._chamar(lambda: cliente.baixar_xml(ambiente, chave))
                if resp is None and self._esgotou_rede:
                    # marcada mesmo quando esta falha aciona o disjuntor
                    self._marcar_erro(chave, ambiente, "", "falha de rede")
                if self._encerrar:
                    return
                if resp is None:
                    if self._stop_requested:
                        self.log_msg.emit("WARN", f"{prefix}[Download] Interrompido pelo usuário.")
                        return
                    continue
                assert isinstance(resp, DownloadResponse)
                continuar = self._tratar_download(resp, chave, cnpj, ambiente, prefix)
                if continuar != "ok":
                    return

    def _tratar_download(self, resp: DownloadResponse, chave: str, cnpj: str, ambiente: int, prefix: str) -> str:
        """Aplica o resultado de um download. Devolve "ok" ou "parar" (empresa pulada ou execução encerrada)."""
        c_stat = resp.c_stat
        if c_stat == "200":
            try:
                eventos = self._gravar_nota(resp, chave, cnpj, ambiente)
            except Exception as exc:  # uma nota com defeito não pode parar as outras
                self._marcar_erro(chave, ambiente, c_stat, str(exc))
                self.log_msg.emit("ERR", f"{prefix}{chave}: {exc}")
                return "ok"
            self.storage.marcar_fila(chave, ambiente, "baixado", c_stat, resp.x_motivo)
            self.summary["NFCe_Saida"] += 1
            self.summary["Eventos"] += eventos
            self.log_msg.emit("OK", f"{prefix}{chave} baixada ({eventos} evento(s)).")
            self.fila_atualizada.emit()
            return "ok"
        if c_stat == "207":
            self.storage.marcar_fila(chave, ambiente, "fora_prazo", c_stat, resp.x_motivo)
            self.summary["Fora_Prazo"] += 1
            self.log_msg.emit("INFO", f"{prefix}{chave}: fora do prazo de download (cStat 207).")
            self.fila_atualizada.emit()
            return "ok"
        if c_stat in ("282", "285"):
            self.log_msg.emit(
                "WARN", f"{prefix}[Download] Problema no certificado (cStat {c_stat}: {resp.x_motivo}). Empresa pulada."
            )
            return "parar"
        if c_stat in ("108", "109"):
            self._encerrar = True
            self.log_msg.emit("WARN", f"[SAE] Serviço paralisado (cStat {c_stat}: {resp.x_motivo}). Execução encerrada.")
            return "parar"
        if c_stat in CSTAT_DEFEITO_REQUISICAO:
            self._encerrar = True
            self.summary["Erros"] += 1
            self.log_msg.emit(
                "ERR",
                f"{prefix}[Download] Defeito de montagem da requisição: cStat={c_stat} - {resp.x_motivo}. "
                f"Execução encerrada. Resposta completa: {resp.raw_xml}",
            )
            return "parar"
        self._marcar_erro(chave, ambiente, c_stat, resp.x_motivo)
        self.log_msg.emit("ERR", f"{prefix}{chave}: cStat={c_stat} - {resp.x_motivo}")
        return "ok"

    def _marcar_erro(self, chave: str, ambiente: int, c_stat: str, detalhe: str) -> None:
        self.storage.marcar_fila(chave, ambiente, "erro", c_stat, detalhe)
        self.summary["Erros"] += 1
        self.fila_atualizada.emit()

    def _gravar_nota(self, resp: DownloadResponse, chave: str, cnpj: str, ambiente: int) -> int:
        """Grava a resposta bruta, confere a resposta e só então grava a NFC-e e seus eventos.

        Devolve o número de eventos gravados. Levanta ValueError se a resposta não confere;
        nesse caso nenhum documento é gravado (só a bruta).
        """
        # 1. a bruta primeiro, para existir também quando a nota falhar (mês tirado da chave)
        mes = f"20{chave[2:4]}-{chave[4:6]}"
        pasta = self.output_dir / cnpj / "SAE_Bruto" / mes
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / f"{chave}.xml").write_bytes(resp.raw_xml.encode("utf-8"))

        # 2. evento que não foi reconhecido pode ser um cancelamento: não grava como autorizada
        if resp.eventos_ignorados > 0:
            raise ValueError("procEventoNFe sem elemento evento")

        # 3. monta e lê tudo antes de gravar qualquer documento
        xml = montar_nfe_proc(resp, chave)
        parsed = parse_xml_document(xml, empresa_cnpj=cnpj, schema="sae_nfce")
        eventos = []
        for evento in resp.eventos:
            xml_evento = montar_proc_evento(evento, resp.tp_amb, resp.ver_aplic)
            eventos.append((xml_evento, parse_xml_document(xml_evento, empresa_cnpj=cnpj, schema="sae_nfce")))

        # 4. confere com a chave pedida e com a empresa
        if parsed.chave != chave:
            raise ValueError("NFe devolvida tem chave diferente da pedida")
        if parsed.categoria != "NFCe_Saida":
            raise ValueError("NFe devolvida não é NFC-e de emissão própria da empresa")
        if any(parsed_evento.chave != chave for _xml, parsed_evento in eventos):
            raise ValueError("evento de outra chave")

        # 5. só então grava os arquivos e o catálogo
        self._gravar_documento(xml, parsed, cnpj, ambiente)
        for xml_evento, parsed_evento in eventos:
            self._gravar_documento(xml_evento, parsed_evento, cnpj, ambiente)
        return len(eventos)

    def _gravar_documento(self, xml: bytes, parsed, cnpj: str, ambiente: int) -> None:
        caminho = save_xml_organized(xml, parsed, self.output_dir, cnpj, estrutura_pastas=self.estrutura_pastas)
        self.storage.upsert_documento(
            parsed=parsed, arquivo_path=caminho, empresa_cnpj=cnpj, ambiente=ambiente, xml_bytes=xml
        )
