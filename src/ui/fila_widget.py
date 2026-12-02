"""Grupo "Fila de Download (NFC-e SAE)": enfileira chaves coladas e dispara o worker que baixa as pendentes."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..nfce_sae_worker import NfceSaeWorker
from ..sae_triagem import triar_chaves_sae
from ..storage import FiscalStorage
from ..workers import EmpresaTarget

ROTA = "sae"
LIMITE_LINHAS = 2000
COLUNAS = ["Chave", "Empresa", "Status", "cStat", "Detalhe", "Atualizado em"]


class FilaWidget(QGroupBox):
    documentos_atualizados = Signal()

    def __init__(
        self,
        storage: FiscalStorage,
        obter_texto: Callable[[], str],
        obter_targets: Callable[[], list[EmpresaTarget]],
        obter_saida: Callable[[], str],
        obter_estrutura: Callable[[], str],
        registrar: Callable[[str, str], None],
        parent=None,
    ) -> None:
        super().__init__("3. Fila de Download (NFC-e SAE)", parent)
        self.storage = storage
        self._obter_texto = obter_texto
        self._obter_targets = obter_targets
        self._obter_saida = obter_saida
        self._obter_estrutura = obter_estrutura
        self._registrar = registrar
        self._worker: Optional[NfceSaeWorker] = None

        lay = QVBoxLayout(self)
        botoes = QHBoxLayout()
        self.btn_enfileirar = QPushButton("Enfileirar chaves")
        self.btn_processar = QPushButton("Processar fila")
        self.btn_processar.setObjectName("btnSuccess")
        self.btn_reprocessar = QPushButton("Reprocessar erros")
        self.btn_reprocessar.setObjectName("btnSecondary")
        self.btn_parar = QPushButton("Parar")
        self.btn_parar.setObjectName("btnDanger")
        self.btn_parar.setEnabled(False)
        self.lbl_contadores = QLabel("")
        for b in (self.btn_enfileirar, self.btn_processar, self.btn_reprocessar, self.btn_parar):
            botoes.addWidget(b)
        botoes.addStretch(1)
        botoes.addWidget(self.lbl_contadores)
        lay.addLayout(botoes)

        # progresso, pausas do 656 e avisos da execução iniciada aqui
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self._teve_aviso = False
        lay.addWidget(self.lbl_status)

        self.tbl_fila = QTableWidget(0, len(COLUNAS))
        self.tbl_fila.setAlternatingRowColors(True)
        self.tbl_fila.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_fila.setHorizontalHeaderLabels(COLUNAS)
        cab = self.tbl_fila.horizontalHeader()
        for i in range(len(COLUNAS)):
            cab.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        cab.setSectionResizeMode(4, QHeaderView.Stretch)
        self.tbl_fila.setMinimumHeight(140)
        lay.addWidget(self.tbl_fila)

        self.btn_enfileirar.clicked.connect(self._on_enfileirar)
        self.btn_processar.clicked.connect(self._on_processar)
        self.btn_reprocessar.clicked.connect(self._on_reprocessar)
        self.btn_parar.clicked.connect(self._on_parar)
        self.atualizar()

    def atualizar(self) -> None:
        c = self.storage.contar_fila(ROTA)
        self.lbl_contadores.setText(
            f"Pendentes: {c['pendente']} | Baixadas: {c['baixado']} | "
            f"Fora do prazo: {c['fora_prazo']} | Erros: {c['erro']}"
        )
        linhas = self.storage.listar_fila(ROTA, limite=LIMITE_LINHAS)
        self.tbl_fila.setRowCount(len(linhas))
        for r, item in enumerate(linhas):
            valores = [
                item.get("chave"),
                item.get("empresa_cnpj"),
                item.get("status"),
                item.get("c_stat"),
                item.get("detalhe"),
                item.get("atualizado_em"),
            ]
            for col, v in enumerate(valores):
                self.tbl_fila.setItem(r, col, QTableWidgetItem("" if v is None else str(v)))

    def enfileirar_chaves(self) -> str:
        """Tria o texto colado, enfileira as aceitas e devolve o relatório."""
        empresas = self.storage.list_empresas(apenas_ativas=True)
        triagem = triar_chaves_sae(self._obter_texto(), empresas, self.storage)
        novas = 0
        aceitas = 0
        for (cnpj, ambiente), chaves in triagem.aceitas.items():
            aceitas += len(chaves)
            novas += self.storage.enfileirar(chaves, cnpj, ambiente, "65", ROTA, "colado")
        ja = len(triagem.ja_baixadas) + (aceitas - novas)
        linhas = [f"{novas} chave(s) enfileirada(s)", f"{ja} já baixada(s) ou já na fila"]
        for motivo, chaves in triagem.recusadas.items():
            if chaves:
                linhas.append(f"{motivo}: {len(chaves)}")
        self.atualizar()
        return "\n".join(linhas)

    def _on_enfileirar(self) -> None:
        QMessageBox.information(self, "Fila de Download", self.enfileirar_chaves())

    def _on_processar(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if self.storage.contar_fila(ROTA)["pendente"] == 0:
            QMessageBox.information(self, "Fila de Download", "Nenhuma chave pendente na fila.")
            return
        targets = [
            t for t in self._obter_targets()
            if self.storage.contar_fila(ROTA, t.certificado.documento)["pendente"] > 0
        ]
        if not targets:
            QMessageBox.information(self, "Fila de Download", "Nenhuma chave pendente na fila.")
            return
        worker = NfceSaeWorker(
            targets=targets,
            storage=self.storage,
            output_dir=self._obter_saida(),
            modo="so_baixar",
            estrutura_pastas=self._obter_estrutura(),
        )
        worker.log_msg.connect(self._registrar)
        worker.log_msg.connect(self.mostrar_aviso)
        worker.progress_info.connect(self.mostrar_progresso)
        worker.fila_atualizada.connect(self.atualizar)
        worker.finished_summary.connect(self._on_finalizado)
        self._worker = worker
        self._teve_aviso = False
        self.lbl_status.setText("")
        self.btn_processar.setEnabled(False)
        self.btn_parar.setEnabled(True)
        worker.start()

    def mostrar_progresso(self, texto: str) -> None:
        """Recebe o progress_info do worker (inclui a contagem regressiva da pausa do 656)."""
        self.lbl_status.setText(texto)

    def mostrar_aviso(self, nivel: str, mensagem: str) -> None:
        """Recebe o log_msg do worker; só WARN e ERR aparecem no status."""
        if nivel in ("WARN", "ERR"):
            self._teve_aviso = True
            self.lbl_status.setText(mensagem)

    def _on_finalizado(self, _resumo: dict) -> None:
        if not self._teve_aviso:
            self.lbl_status.setText("Fila processada.")
        self.btn_processar.setEnabled(True)
        self.btn_parar.setEnabled(False)
        self.atualizar()
        self.documentos_atualizados.emit()

    def _on_reprocessar(self) -> None:
        self.storage.reabrir_erros(ROTA)
        self.atualizar()

    def _on_parar(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
