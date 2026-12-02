from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QThread, Signal

from .config import SAE_INTERVALO_INICIAL_SEG, SAE_MAX_DIAS, SAE_SOBREPOSICAO_DIAS
from .sae_client import ListagemResponse, SaeClient
from .storage import FiscalStorage
from .workers import EmpresaTarget

TZ_BRASILIA = timezone(timedelta(hours=-3))
_FORMATO_DH = "%Y-%m-%dT%H:%M"
ROTA_SAE = "sae"
# Defeito de montagem da requisição: encerra a execução e registra a resposta completa.
CSTAT_DEFEITO_REQUISICAO = frozenset({"215", "587", "588", "404", "402", "102", "103", "201", "202"})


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
    """Lista as NFC-e de SP no SAE-NFC-e, enfileira as chaves e (na tarefa seguinte) baixa os XMLs."""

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
        try:
            self._executar()
        finally:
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
            if self.modo == "listar_e_baixar":
                cliente = SaeClient(target.certificado)
                resultado = self._listar(cliente, target, prefix)
                if resultado == "encerrar":
                    return
                if resultado == "pular_empresa":
                    continue
            self._baixar(target, prefix)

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

    def _chamar(self, fn: Callable[[], object]) -> Optional[object]:
        """Ponto único das chamadas ao SAE; a tarefa seguinte trata aqui 656 e falhas de rede."""
        return fn()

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
        primeira_chamada = True
        intervalo = self._intervalo()

        while True:
            if self._stop_requested:
                self.log_msg.emit("WARN", f"{prefix}[Listagem] Interrompida pelo usuário.")
                return "ok"
            if not primeira_chamada:
                time.sleep(intervalo)
            primeira_chamada = False

            self.progress_info.emit(f"{prefix}listando a partir de {inicio}")
            resp = self._chamar(lambda: cliente.listar_chaves(ambiente, inicio))
            if resp is None:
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
        novas = [c for c in resp.chaves if not self.storage.has_full_xml(c)]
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

    # ---- fase de download (Task 8) ----
    def _baixar(self, target: EmpresaTarget, prefix: str) -> None:
        """Baixa os XMLs pendentes da empresa. Implementado na tarefa seguinte."""
