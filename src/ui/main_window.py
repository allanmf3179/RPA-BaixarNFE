"""Interface Desktop PySide6 para Download e Gestão de XMLs (CT-e, NF-e Entrada e NF-e Saída)."""

from __future__ import annotations

import os
import re
import webbrowser
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..certificado import (
    CertificadoA1,
    CertificadoError,
    carregar_certificado_pfx,
)
from ..config import (
    AMBIENTE_HOMOLOGACAO,
    AMBIENTE_PRODUCAO,
    APP_NAME,
    APP_VERSION,
    DEFAULT_OUTPUT_DIR,
    MANIFESTACAO_EVENTOS,
    PORTAL_NFE_URL,
    PORTAL_SEFAZ_SP_CONSULTA,
    PORTAL_SEFAZ_SP_HOME,
    UF_TO_CODE,
)
from ..organizer import OrganizeResult, extrair_chaves_e_numeros_planilha
from ..portal_scraper import PortalAssistidoWorker
from ..sefaz_client import SefazClient
from ..storage import FiscalStorage
from ..nfce_sae_worker import NfceSaeWorker
from ..workers import DownloadWorker, EmpresaTarget, KeyQueryWorker, OrganizeWorker
from .fila_widget import FilaWidget


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}
QGroupBox {
    border: 1px solid #334155;
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px;
    font-weight: 600;
    color: #93c5fd;
    background-color: #1e293b;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
QLineEdit, QComboBox, QPlainTextEdit {
    background-color: #0f172a;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 6px 10px;
    color: #f8fafc;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {
    border-color: #38bdf8;
}
QPushButton {
    background-color: #2563eb;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1d4ed8;
}
QPushButton:disabled {
    background-color: #334155;
    color: #64748b;
}
QPushButton#btnSuccess {
    background-color: #059669;
}
QPushButton#btnSuccess:hover {
    background-color: #047857;
}
QPushButton#btnDanger {
    background-color: #dc2626;
}
QPushButton#btnDanger:hover {
    background-color: #b91c1c;
}
QPushButton#btnSecondary {
    background-color: #334155;
}
QPushButton#btnSecondary:hover {
    background-color: #475569;
}
QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 8px;
    background-color: #0f172a;
}
QTabBar::tab {
    background-color: #1e293b;
    color: #94a3b8;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #2563eb;
    color: #ffffff;
}
QTableWidget {
    background-color: #0f172a;
    alternate-background-color: #1e293b;
    gridline-color: #334155;
    border: 1px solid #334155;
    border-radius: 6px;
}
QHeaderView::section {
    background-color: #1e293b;
    color: #cbd5e1;
    padding: 6px;
    border: none;
    border-right: 1px solid #334155;
    border-bottom: 1px solid #334155;
    font-weight: 600;
}
QProgressBar {
    border: 1px solid #334155;
    border-radius: 6px;
    text-align: center;
    background-color: #1e293b;
    height: 20px;
}
QProgressBar::chunk {
    background-color: #10b981;
    border-radius: 5px;
}
QFrame#kpiCard {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 10px;
}
QFrame#infoBanner {
    background-color: #172554;
    border: 1px solid #1d4ed8;
    border-radius: 6px;
    padding: 8px 12px;
}
"""


class MainWindow(QMainWindow):
    """Janela principal do aplicativo desktop."""

    def __init__(self, storage: Optional[FiscalStorage] = None) -> None:
        super().__init__()
        self.storage = storage or FiscalStorage()
        self.certificado: Optional[CertificadoA1] = None
        self.download_worker: Optional[DownloadWorker] = None
        self.sae_worker: Optional[NfceSaeWorker] = None
        self._sae_targets: list[EmpresaTarget] = []
        self._parada_pedida = False
        self.key_worker: Optional[KeyQueryWorker] = None
        self.org_worker: Optional[OrganizeWorker] = None
        self.portal_worker: Optional[PortalAssistidoWorker] = None
        self._portal_queue: list[str] = []
        self._portal_idx: int = 0
        self._current_docs: list[dict] = []

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1240, 840)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._load_saved_config()
        self._refresh_empresas_ui()
        self._refresh_documents_table()

    # =========================================================================
    # Construção da UI
    # =========================================================================
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        root.addWidget(self._build_cert_group())

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_tab_download(), "1. Download SEFAZ (DF-e)")
        self.tabs.addTab(self._build_tab_empresas(), "2. Empresas & Certificados")
        self.tabs.addTab(self._build_tab_documentos(), "3. Documentos Baixados")
        self.tabs.addTab(self._build_tab_chaves(), "4. Consulta por Chave / NF-e Saída")
        self.tabs.addTab(self._build_tab_organizador(), "5. Organizador & Conciliação Local")
        root.addWidget(self.tabs, 1)

    def _build_cert_group(self) -> QGroupBox:
        grp = QGroupBox("Empresa Ativa, Certificado Digital A1 (.pfx / .p12) e Destino dos XMLs")
        grid = QGridLayout(grp)
        grid.setSpacing(8)

        self.cb_empresas = QComboBox()
        self.cb_empresas.currentIndexChanged.connect(self._on_empresa_combo_changed)
        self.btn_manage_emp = QPushButton("Gerenciar Empresas")
        self.btn_manage_emp.setObjectName("btnSecondary")
        self.btn_manage_emp.clicked.connect(lambda: self.tabs.setCurrentIndex(1))

        grid.addWidget(QLabel("Empresa Cadastrada:"), 0, 0)
        grid.addWidget(self.cb_empresas, 0, 1, 1, 6)
        grid.addWidget(self.btn_manage_emp, 0, 7, 1, 2)

        self.ed_pfx = QLineEdit()
        self.ed_pfx.setPlaceholderText("Selecione o arquivo .pfx ou .p12 do Certificado Digital A1...")
        btn_pfx = QPushButton("Selecionar .PFX")
        btn_pfx.setObjectName("btnSecondary")
        btn_pfx.clicked.connect(self._on_browse_pfx)

        self.ed_senha = QLineEdit()
        self.ed_senha.setEchoMode(QLineEdit.Password)
        self.ed_senha.setPlaceholderText("Senha do certificado")
        self.ed_senha.returnPressed.connect(self._on_load_cert)

        self.btn_load_cert = QPushButton("Carregar & Salvar no Banco")
        self.btn_load_cert.setObjectName("btnSuccess")
        self.btn_load_cert.clicked.connect(self._on_load_cert)

        grid.addWidget(QLabel("Certificado A1:"), 1, 0)
        grid.addWidget(self.ed_pfx, 1, 1, 1, 3)
        grid.addWidget(btn_pfx, 1, 4)
        grid.addWidget(QLabel("Senha:"), 1, 5)
        grid.addWidget(self.ed_senha, 1, 6)
        grid.addWidget(self.btn_load_cert, 1, 7, 1, 2)

        self.ed_output = QLineEdit()
        btn_out = QPushButton("Pasta Destino")
        btn_out.setObjectName("btnSecondary")
        btn_out.clicked.connect(self._on_browse_output)

        self.cb_uf = QComboBox()
        for uf in sorted(UF_TO_CODE.keys()):
            self.cb_uf.addItem(uf, uf)
        self.cb_uf.setCurrentText("SP")

        self.cb_amb = QComboBox()
        self.cb_amb.addItem("1 - Produção", AMBIENTE_PRODUCAO)
        self.cb_amb.addItem("2 - Homologação", AMBIENTE_HOMOLOGACAO)

        self.cb_estrutura_pastas = QComboBox()
        self.cb_estrutura_pastas.addItem("CNPJ / Tipo (NFe_Entrada, NFe_Saida, CTe) / Mês", "tipo_mes")
        self.cb_estrutura_pastas.addItem("CNPJ / Tipo (NFe_Entrada, NFe_Saida, CTe) [Direto]", "tipo_direto")
        self.cb_estrutura_pastas.addItem("CNPJ / Mês / Tipo (NFe_Entrada, NFe_Saida, CTe)", "mes_tipo")

        grid.addWidget(QLabel("Salvar XMLs em:"), 2, 0)
        grid.addWidget(self.ed_output, 2, 1, 1, 3)
        grid.addWidget(btn_out, 2, 4)
        grid.addWidget(QLabel("UF:"), 2, 5)
        grid.addWidget(self.cb_uf, 2, 6)
        grid.addWidget(self.cb_amb, 2, 7, 1, 2)

        grid.addWidget(QLabel("Separar Pastas:"), 3, 0)
        grid.addWidget(self.cb_estrutura_pastas, 3, 1, 1, 8)

        self.lbl_cert_status = QLabel("Nenhum certificado carregado.")
        self.lbl_cert_status.setStyleSheet("color: #f59e0b; font-weight: 600;")
        grid.addWidget(self.lbl_cert_status, 4, 0, 1, 9)
        return grp

    def _build_tab_download(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        banner = QFrame()
        banner.setObjectName("infoBanner")
        b_lay = QVBoxLayout(banner)
        lbl_info = QLabel(
            "<b>Como funciona na SEFAZ (Padrão Nacional DistDFe):</b><br>"
            "• <b>NF-e Entrada</b> (NFeDistribuicaoDFe + Manifestação 210210): baixa resumos emitidos contra seu CNPJ, manifesta Ciência automaticamente e baixa o XML completo.<br>"
            "• <b>CT-e</b> (CTeDistribuicaoDFe): baixa XMLs completos de CT-e (emitidos ou tomados/vinculados ao seu CNPJ).<br>"
            "• <b>NF-e Saída</b>: o DistDFe retorna NF-e de saída se o CNPJ constar em &lt;autXML&gt; (além de eventos CC-e/Cancelamento). Para NF-e de saída própria sem &lt;autXML&gt; (cStat 641), utilize a Aba 3 (Protocolo/Portal) ou Aba 4 (Organizador).<br>"
            "• <b>NFC-e de emissão própria (SP)</b>: baixada pelo SAE-NFC-e da SEFAZ-SP (listagem e download por chave), limitada aos últimos 100 dias."
        )
        lbl_info.setWordWrap(True)
        b_lay.addWidget(lbl_info)
        lay.addWidget(banner)

        row_opts = QHBoxLayout()
        grp_tipos = QGroupBox("Documentos e Manifestação")
        g_lay = QVBoxLayout(grp_tipos)
        self.chk_nfe = QCheckBox("Baixar NF-e (Entrada e Saída via autXML / Eventos)")
        self.chk_nfe.setChecked(True)
        self.chk_cte = QCheckBox("Baixar CT-e (CTeDistribuicaoDFe)")
        self.chk_cte.setChecked(True)
        self.chk_nfce_sae = QCheckBox("Baixar NFC-e de emissão própria (SAE SEFAZ-SP, últimos 100 dias)")
        self.chk_nfce_sae.setChecked(False)
        self.chk_manifest = QCheckBox("Manifestação Automática para liberar XML completo de NF-e Entrada (resNFe)")
        self.chk_manifest.setChecked(True)

        man_row = QHBoxLayout()
        man_row.addWidget(QLabel("Tipo de Manifestação:"))
        self.cb_manifest_evt = QComboBox()
        for code, desc in MANIFESTACAO_EVENTOS.items():
            self.cb_manifest_evt.addItem(f"{code} - {desc}", code)
        man_row.addWidget(self.cb_manifest_evt, 1)

        comp_row = QHBoxLayout()
        comp_row.addWidget(QLabel("Filtrar Meses (opcional, ex: 2026-10, 2026-11):"))
        self.ed_comp_filtro = QLineEdit()
        self.ed_comp_filtro.setPlaceholderText("Vazio = baixa todos os meses retornados pela SEFAZ")
        comp_row.addWidget(self.ed_comp_filtro, 1)

        self.chk_ignore_cooldown = QCheckBox("Ignorar bloqueio de cooldown local (usar com cautela para evitar cStat 656)")

        g_lay.addWidget(self.chk_nfe)
        g_lay.addWidget(self.chk_cte)
        g_lay.addWidget(self.chk_nfce_sae)
        g_lay.addWidget(self.chk_manifest)
        g_lay.addLayout(man_row)
        g_lay.addLayout(comp_row)
        g_lay.addWidget(self.chk_ignore_cooldown)

        grp_nsu = QGroupBox("Controle de NSU (Último Número Sequencial Único)")
        nsu_form = QFormLayout(grp_nsu)
        self.lbl_nsu_nfe = QLabel("ultNSU: - | maxNSU: - | Cooldown: Livre")
        self.lbl_nsu_cte = QLabel("ultNSU: - | maxNSU: - | Cooldown: Livre")

        reset_row = QHBoxLayout()
        self.ed_custom_nsu = QLineEdit()
        self.ed_custom_nsu.setPlaceholderText("NSU inicial (ex: 0)")
        btn_set_nfe_nsu = QPushButton("Definir NSU NF-e")
        btn_set_nfe_nsu.setObjectName("btnSecondary")
        btn_set_nfe_nsu.clicked.connect(lambda: self._on_set_nsu("nfe"))
        btn_set_cte_nsu = QPushButton("Definir NSU CT-e")
        btn_set_cte_nsu.setObjectName("btnSecondary")
        btn_set_cte_nsu.clicked.connect(lambda: self._on_set_nsu("cte"))
        reset_row.addWidget(self.ed_custom_nsu)
        reset_row.addWidget(btn_set_nfe_nsu)
        reset_row.addWidget(btn_set_cte_nsu)

        nsu_form.addRow("NF-e DistDFe:", self.lbl_nsu_nfe)
        nsu_form.addRow("CT-e DistDFe:", self.lbl_nsu_cte)
        nsu_form.addRow("Ajuste Manual:", reset_row)

        row_opts.addWidget(grp_tipos, 3)
        row_opts.addWidget(grp_nsu, 2)
        lay.addLayout(row_opts)

        ctrl_row = QHBoxLayout()
        self.btn_start_dl = QPushButton("Baixar Empresa Selecionada")
        self.btn_start_dl.setObjectName("btnSuccess")
        self.btn_start_dl.clicked.connect(self._on_start_download)

        self.btn_start_all_dl = QPushButton("Baixar TODAS as Empresas Ativas")
        self.btn_start_all_dl.clicked.connect(self._on_start_download_all)

        self.btn_stop_dl = QPushButton("Parar")
        self.btn_stop_dl.setObjectName("btnDanger")
        self.btn_stop_dl.setEnabled(False)
        self.btn_stop_dl.clicked.connect(self._on_stop_download)

        self.lbl_dl_progress = QLabel("Aguardando início.")
        ctrl_row.addWidget(self.btn_start_dl)
        ctrl_row.addWidget(self.btn_start_all_dl)
        ctrl_row.addWidget(self.btn_stop_dl)
        ctrl_row.addWidget(self.lbl_dl_progress, 1)
        lay.addLayout(ctrl_row)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Consolas", 10))
        lay.addWidget(self.txt_log, 1)
        return w

    def _build_tab_empresas(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grp = QGroupBox("Cadastrar / Editar Empresa e Certificado Digital A1")
        form = QGridLayout(grp)
        form.setSpacing(8)

        self.ed_emp_pfx = QLineEdit()
        self.ed_emp_pfx.setPlaceholderText("Arquivo .pfx ou .p12 da empresa...")
        btn_emp_pfx = QPushButton("Selecionar .PFX")
        btn_emp_pfx.setObjectName("btnSecondary")
        btn_emp_pfx.clicked.connect(self._on_browse_emp_pfx)

        self.ed_emp_senha = QLineEdit()
        self.ed_emp_senha.setEchoMode(QLineEdit.Password)
        self.ed_emp_senha.setPlaceholderText("Senha do .pfx")

        self.chk_emp_save_pwd = QCheckBox("Salvar senha protegida (DPAPI Windows)")
        self.chk_emp_save_pwd.setChecked(True)

        self.ed_emp_apelido = QLineEdit()
        self.ed_emp_apelido.setPlaceholderText("Apelido / Filial (opcional, ex: Matriz SP)")

        self.cb_emp_uf = QComboBox()
        for uf in sorted(UF_TO_CODE.keys()):
            self.cb_emp_uf.addItem(uf, uf)
        self.cb_emp_uf.setCurrentText("SP")

        self.cb_emp_amb = QComboBox()
        self.cb_emp_amb.addItem("1 - Produção", AMBIENTE_PRODUCAO)
        self.cb_emp_amb.addItem("2 - Homologação", AMBIENTE_HOMOLOGACAO)

        self.chk_emp_ativa = QCheckBox("Ativa para download em lote")
        self.chk_emp_ativa.setChecked(True)

        form.addWidget(QLabel("Certificado (.pfx):"), 0, 0)
        form.addWidget(self.ed_emp_pfx, 0, 1, 1, 4)
        form.addWidget(btn_emp_pfx, 0, 5)
        form.addWidget(QLabel("Senha:"), 0, 6)
        form.addWidget(self.ed_emp_senha, 0, 7)

        form.addWidget(QLabel("Apelido:"), 1, 0)
        form.addWidget(self.ed_emp_apelido, 1, 1, 1, 2)
        form.addWidget(QLabel("UF:"), 1, 3)
        form.addWidget(self.cb_emp_uf, 1, 4)
        form.addWidget(QLabel("Ambiente:"), 1, 5)
        form.addWidget(self.cb_emp_amb, 1, 6)
        form.addWidget(self.chk_emp_ativa, 1, 7)

        form.addWidget(self.chk_emp_save_pwd, 2, 1, 1, 3)

        btn_row = QHBoxLayout()
        btn_save_emp = QPushButton("Validar & Salvar no Banco (SQLite)")
        btn_save_emp.setObjectName("btnSuccess")
        btn_save_emp.clicked.connect(self._on_save_empresa)

        btn_toggle_ativa = QPushButton("Ativar / Desativar Lote")
        btn_toggle_ativa.setObjectName("btnSecondary")
        btn_toggle_ativa.clicked.connect(self._on_toggle_empresa_ativa)

        btn_del_emp = QPushButton("Remover Empresa")
        btn_del_emp.setObjectName("btnDanger")
        btn_del_emp.clicked.connect(self._on_delete_empresa)

        btn_row.addWidget(btn_save_emp)
        btn_row.addWidget(btn_toggle_ativa)
        btn_row.addWidget(btn_del_emp)
        btn_row.addStretch(1)

        lay.addWidget(grp)
        lay.addLayout(btn_row)

        self.tbl_empresas = QTableWidget(0, 9)
        self.tbl_empresas.setAlternatingRowColors(True)
        self.tbl_empresas.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_empresas.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_empresas.setHorizontalHeaderLabels([
            "Ativa", "CNPJ / CPF", "Razão Social / Apelido", "UF", "Ambiente",
            "Validade", "Certificado no Banco", "Senha Salva", "Arquivo Origem",
        ])
        self.tbl_empresas.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tbl_empresas.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl_empresas.horizontalHeader().setSectionResizeMode(8, QHeaderView.Stretch)
        self.tbl_empresas.clicked.connect(self._on_empresa_table_clicked)
        lay.addWidget(self.tbl_empresas, 1)
        return w

    def _build_tab_documentos(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        # KPI cards
        kpi_row = QHBoxLayout()
        self.lbl_kpi_entrada = self._make_kpi(kpi_row, "NF-e Entrada", "0", "#38bdf8")
        self.lbl_kpi_saida = self._make_kpi(kpi_row, "NF-e Saída", "0", "#10b981")
        self.lbl_kpi_cte = self._make_kpi(kpi_row, "CT-e", "0", "#a78bfa")
        self.lbl_kpi_eventos = self._make_kpi(kpi_row, "Eventos / Resumos", "0", "#f59e0b")
        lay.addLayout(kpi_row)

        # Filtros e ações
        flt_row = QHBoxLayout()
        self.cb_filter_emp = QComboBox()
        self.cb_filter_emp.addItem("Todas as Empresas", "")
        self.cb_filter_emp.currentIndexChanged.connect(self._refresh_documents_table)

        self.cb_filter_cat = QComboBox()
        self.cb_filter_cat.addItems(["Todos", "NFe_Entrada", "NFe_Saida", "NFCe_Saida", "CTe", "Eventos", "Resumos"])
        self.cb_filter_cat.currentTextChanged.connect(self._refresh_documents_table)

        self.cb_filter_comp = QComboBox()
        self.cb_filter_comp.addItem("Todas")
        self.cb_filter_comp.currentTextChanged.connect(self._refresh_documents_table)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Filtrar por Chave, Número, CNPJ ou Razão Social...")
        self.ed_search.textChanged.connect(self._refresh_documents_table)

        btn_refresh = QPushButton("Atualizar")
        btn_refresh.setObjectName("btnSecondary")
        btn_refresh.clicked.connect(self._refresh_documents_table)

        btn_manifest_sel = QPushButton("Manifestar Ciência (210210)")
        btn_manifest_sel.clicked.connect(lambda: self._on_manifest_selected("210210"))

        btn_confirm_sel = QPushButton("Confirmar Operação (210200)")
        btn_confirm_sel.setObjectName("btnSuccess")
        btn_confirm_sel.clicked.connect(lambda: self._on_manifest_selected("210200"))

        btn_export_xlsx = QPushButton("Exportar Excel")
        btn_export_xlsx.setObjectName("btnSecondary")
        btn_export_xlsx.clicked.connect(self._on_export_excel)

        btn_open_folder = QPushButton("Abrir Pasta XML")
        btn_open_folder.setObjectName("btnSecondary")
        btn_open_folder.clicked.connect(self._on_open_output_folder)

        flt_row.addWidget(QLabel("Empresa:"))
        flt_row.addWidget(self.cb_filter_emp)
        flt_row.addWidget(QLabel("Categoria:"))
        flt_row.addWidget(self.cb_filter_cat)
        flt_row.addWidget(QLabel("Mês:"))
        flt_row.addWidget(self.cb_filter_comp)
        flt_row.addWidget(self.ed_search, 1)
        flt_row.addWidget(btn_refresh)
        flt_row.addWidget(btn_manifest_sel)
        flt_row.addWidget(btn_confirm_sel)
        flt_row.addWidget(btn_export_xlsx)
        flt_row.addWidget(btn_open_folder)
        lay.addLayout(flt_row)

        self.tbl_docs = QTableWidget(0, 10)
        self.tbl_docs.setAlternatingRowColors(True)
        self.tbl_docs.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_docs.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_docs.setHorizontalHeaderLabels([
            "Categoria", "Modelo", "Número", "Série", "Emissão",
            "Emitente", "Destinatário", "Valor (R$)", "Manifesto", "Chave de Acesso",
        ])
        self.tbl_docs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tbl_docs.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.tbl_docs.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.tbl_docs.doubleClicked.connect(self._on_open_selected_xml)
        lay.addWidget(self.tbl_docs, 1)
        return w

    def _build_tab_chaves(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        # Extração automática das chaves de saída detectadas em Eventos no SQLite
        grp_ext = QGroupBox("1. Chaves de Acesso (Extrair NFe_Saida dos Eventos do SQLite ou Colar/Importar)")
        ext_lay = QVBoxLayout(grp_ext)

        filt_row = QHBoxLayout()
        filt_row.addWidget(QLabel("Meses (ex: 2026-10, 2026-11):"))
        self.ed_saida_mes = QLineEdit()
        self.ed_saida_mes.setPlaceholderText("Vazio = todos os meses")
        filt_row.addWidget(self.ed_saida_mes)
        filt_row.addWidget(QLabel("NF inicial (>=):"))
        self.ed_saida_min_nnf = QLineEdit()
        self.ed_saida_min_nnf.setPlaceholderText("Ex: 23477")
        self.ed_saida_min_nnf.setMaximumWidth(120)
        filt_row.addWidget(self.ed_saida_min_nnf)
        btn_load_ev_keys = QPushButton("Carregar Chaves de Saída Pendentes (Eventos)")
        btn_load_ev_keys.clicked.connect(self._on_load_saida_eventos)
        filt_row.addWidget(btn_load_ev_keys)
        ext_lay.addLayout(filt_row)

        self.txt_chaves = QPlainTextEdit()
        self.txt_chaves.setMaximumHeight(115)
        self.txt_chaves.setPlaceholderText("Cole aqui chaves de 44 dígitos (uma por linha) ou clique em 'Carregar Chaves de Saída Pendentes'...")
        ext_lay.addWidget(self.txt_chaves)

        btn_row = QHBoxLayout()
        btn_import_keys = QPushButton("Importar Chaves de Arquivo (.txt/.csv/.xls/.xlsx)")
        btn_import_keys.setObjectName("btnSecondary")
        btn_import_keys.clicked.connect(self._on_import_keys_file)

        self.btn_query_keys = QPushButton("Consultar / Baixar via SEFAZ SOAP (DistDFe / Protocolo)")
        self.btn_query_keys.setObjectName("btnSuccess")
        self.btn_query_keys.clicked.connect(self._on_query_keys)

        btn_row.addWidget(btn_import_keys)
        btn_row.addWidget(self.btn_query_keys)
        btn_row.addStretch(1)
        ext_lay.addLayout(btn_row)
        lay.addWidget(grp_ext)

        # Raspagem Assistida SEFAZ-SP / Portal Nacional (usuário resolve o CAPTCHA manualmente)
        grp_portal = QGroupBox("2. Raspagem Assistida SEFAZ-SP / Portal Nacional (Navegador c/ Certificado A1 + CAPTCHA Manual)")
        p_lay = QVBoxLayout(grp_portal)
        lbl_p = QLabel(
            "O navegador Chromium abre visível usando o <b>Certificado A1 direto do SQLite</b> (sem instalar no Windows). "
            "Você resolve o <b>CAPTCHA manualmente</b> na tela e clica para baixar: o app captura cada <b>.xml / .zip</b>, "
            "separa em <b>NFe_Saida</b> e salva no SQLite automaticamente."
        )
        lbl_p.setWordWrap(True)
        p_lay.addWidget(lbl_p)

        p_ctrl = QHBoxLayout()
        self.cb_portal_url = QComboBox()
        self.cb_portal_url.addItem("SEFAZ-SP — Consulta NF-e (nfe.fazenda.sp.gov.br)", PORTAL_SEFAZ_SP_CONSULTA)
        self.cb_portal_url.addItem("SEFAZ-SP — Portal NF-e (Home)", PORTAL_SEFAZ_SP_HOME)
        self.cb_portal_url.addItem("Portal Nacional NF-e (nfe.fazenda.gov.br)", PORTAL_NFE_URL)

        self.btn_open_portal = QPushButton("Abrir Navegador c/ Certificado")
        self.btn_open_portal.setObjectName("btnSuccess")
        self.btn_open_portal.clicked.connect(self._on_open_portal_browser)

        self.btn_fill_next_key = QPushButton("Preencher Próxima Chave da Fila (0/0)")
        self.btn_fill_next_key.setEnabled(False)
        self.btn_fill_next_key.clicked.connect(self._on_fill_next_portal_key)

        self.btn_capture_portal = QPushButton("Capturar XML da Tela")
        self.btn_capture_portal.setObjectName("btnSecondary")
        self.btn_capture_portal.setEnabled(False)
        self.btn_capture_portal.clicked.connect(self._on_capture_portal_page)

        self.btn_close_portal = QPushButton("Fechar Navegador")
        self.btn_close_portal.setObjectName("btnDanger")
        self.btn_close_portal.setEnabled(False)
        self.btn_close_portal.clicked.connect(self._on_close_portal_browser)

        p_ctrl.addWidget(self.cb_portal_url, 1)
        p_ctrl.addWidget(self.btn_open_portal)
        p_ctrl.addWidget(self.btn_fill_next_key)
        p_ctrl.addWidget(self.btn_capture_portal)
        p_ctrl.addWidget(self.btn_close_portal)
        p_lay.addLayout(p_ctrl)

        p_opt = QHBoxLayout()
        self.chk_portal_auto_next = QCheckBox("Preencher próxima chave da fila automaticamente após cada XML baixado")
        self.chk_portal_auto_next.setChecked(True)
        self.lbl_portal_status = QLabel("Navegador fechado.")
        self.lbl_portal_status.setStyleSheet("color: #94a3b8; font-weight: 600;")
        p_opt.addWidget(self.chk_portal_auto_next)
        p_opt.addStretch(1)
        p_opt.addWidget(self.lbl_portal_status)
        p_lay.addLayout(p_opt)
        lay.addWidget(grp_portal)

        self.fila_widget = FilaWidget(
            self.storage,
            lambda: self.txt_chaves.toPlainText(),
            self._carregar_targets_ativos,
            lambda: self.ed_output.text().strip() or str(DEFAULT_OUTPUT_DIR),
            lambda: str(self.cb_estrutura_pastas.currentData()),
            self._append_log,
        )
        self.fila_widget.documentos_atualizados.connect(self._refresh_documents_table)
        lay.addWidget(self.fila_widget)

        self.tbl_keys = QTableWidget(0, 4)
        self.tbl_keys.setAlternatingRowColors(True)
        self.tbl_keys.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_keys.setHorizontalHeaderLabels(["Chave de Acesso", "Tipo", "Status", "Detalhes"])
        self.tbl_keys.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_keys.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl_keys.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_keys.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.tbl_keys, 1)
        return w

    def _build_tab_organizador(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grp = QGroupBox("Classificar XMLs Existentes (Entrada / Saída / CT-e / Eventos) e Conciliar com Livros (.xls/.xlsx)")
        form = QFormLayout(grp)

        row_src = QHBoxLayout()
        self.ed_org_src = QLineEdit()
        btn_org_src = QPushButton("Selecionar Pasta de XMLs")
        btn_org_src.setObjectName("btnSecondary")
        btn_org_src.clicked.connect(self._on_browse_org_src)
        row_src.addWidget(self.ed_org_src, 1)
        row_src.addWidget(btn_org_src)

        self.ed_org_cnpj = QLineEdit()
        self.ed_org_cnpj.setPlaceholderText("CNPJ da empresa (14 dígitos - preenchido automaticamente ao carregar certificado)")

        row_ent = QHBoxLayout()
        self.ed_plan_ent = QLineEdit()
        self.ed_plan_ent.setPlaceholderText("Opcional: planilha Registro de Entradas (.xls/.xlsx)")
        btn_ent = QPushButton("Selecionar")
        btn_ent.setObjectName("btnSecondary")
        btn_ent.clicked.connect(lambda: self._on_browse_sheet(self.ed_plan_ent))
        row_ent.addWidget(self.ed_plan_ent, 1)
        row_ent.addWidget(btn_ent)

        row_sai = QHBoxLayout()
        self.ed_plan_sai = QLineEdit()
        self.ed_plan_sai.setPlaceholderText("Opcional: planilha Registro de Saídas (.xls/.xlsx)")
        btn_sai = QPushButton("Selecionar")
        btn_sai.setObjectName("btnSecondary")
        btn_sai.clicked.connect(lambda: self._on_browse_sheet(self.ed_plan_sai))
        row_sai.addWidget(self.ed_plan_sai, 1)
        row_sai.addWidget(btn_sai)

        form.addRow("Pasta de Origem:", row_src)
        form.addRow("CNPJ Referência:", self.ed_org_cnpj)
        form.addRow("Livro Entradas (.xls):", row_ent)
        form.addRow("Livro Saídas (.xls):", row_sai)
        lay.addWidget(grp)

        act_row = QHBoxLayout()
        self.btn_run_org = QPushButton("Organizar XMLs e Conciliar")
        self.btn_run_org.setObjectName("btnSuccess")
        self.btn_run_org.clicked.connect(self._on_run_organize)
        self.pb_org = QProgressBar()
        self.pb_org.setValue(0)
        act_row.addWidget(self.btn_run_org)
        act_row.addWidget(self.pb_org, 1)
        lay.addLayout(act_row)

        self.txt_org_report = QPlainTextEdit()
        self.txt_org_report.setReadOnly(True)
        self.txt_org_report.setFont(QFont("Consolas", 10))
        lay.addWidget(self.txt_org_report, 1)
        return w

    def _make_kpi(self, parent_layout: QHBoxLayout, title: str, value: str, color: str) -> QLabel:
        card = QFrame()
        card.setObjectName("kpiCard")
        v = QVBoxLayout(card)
        lbl_t = QLabel(title)
        lbl_t.setStyleSheet("color: #94a3b8; font-size: 12px;")
        lbl_v = QLabel(value)
        lbl_v.setStyleSheet(f"color: {color}; font-size: 18px; font-weight: 700;")
        v.addWidget(lbl_t)
        v.addWidget(lbl_v)
        parent_layout.addWidget(card, 1)
        return lbl_v

    # =========================================================================
    # Config & Certificado
    # =========================================================================
    def _load_saved_config(self) -> None:
        saved_pfx = self.storage.get_config("last_pfx_path", "")
        if not saved_pfx:
            arquivos_dir = Path(DEFAULT_OUTPUT_DIR).parent / "Arquivos"
            if arquivos_dir.is_dir():
                pfx_files = sorted(arquivos_dir.glob("*.pfx"))
                if pfx_files:
                    saved_pfx = str(pfx_files[0])
        self.ed_pfx.setText(saved_pfx)
        self.ed_output.setText(self.storage.get_config("last_output_dir", str(DEFAULT_OUTPUT_DIR)))
        saved_uf = self.storage.get_config("last_uf", "SP")
        if saved_uf in UF_TO_CODE:
            self.cb_uf.setCurrentText(saved_uf)
        saved_amb = self.storage.get_config("last_ambiente", "1")
        idx = self.cb_amb.findData(int(saved_amb))
        if idx >= 0:
            self.cb_amb.setCurrentIndex(idx)
        saved_est = self.storage.get_config("last_estrutura_pastas", "tipo_mes")
        idx_est = self.cb_estrutura_pastas.findData(saved_est)
        if idx_est >= 0:
            self.cb_estrutura_pastas.setCurrentIndex(idx_est)
        self.chk_nfce_sae.setChecked(self.storage.get_config("nfce_sae_ativo", "0") == "1")

    def _save_current_config(self) -> None:
        self.storage.set_config("nfce_sae_ativo", "1" if self.chk_nfce_sae.isChecked() else "0")
        self.storage.set_config("last_pfx_path", self.ed_pfx.text().strip())
        self.storage.set_config("last_output_dir", self.ed_output.text().strip())
        self.storage.set_config("last_uf", self.cb_uf.currentText())
        self.storage.set_config("last_ambiente", str(self.cb_amb.currentData()))
        self.storage.set_config("last_estrutura_pastas", str(self.cb_estrutura_pastas.currentData()))

    def _on_browse_pfx(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecionar Certificado Digital A1", "", "Certificado PKCS#12 (*.pfx *.p12)"
        )
        if path:
            self.ed_pfx.setText(path)

    def _on_browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Destino", self.ed_output.text())
        if folder:
            self.ed_output.setText(folder)
            self._save_current_config()

    def _on_load_cert(self) -> None:
        pfx = self.ed_pfx.text().strip()
        senha = self.ed_senha.text()
        if not pfx:
            QMessageBox.warning(self, "Atenção", "Selecione o arquivo .pfx/.p12 primeiro.")
            return
        try:
            cert = carregar_certificado_pfx(pfx, senha)
        except CertificadoError as exc:
            self.certificado = None
            self.lbl_cert_status.setText(f"Erro: {exc}")
            self.lbl_cert_status.setStyleSheet("color: #ef4444; font-weight: 600;")
            QMessageBox.critical(self, "Erro no Certificado", str(exc))
            return

        uf = self.cb_uf.currentText()
        amb = int(self.cb_amb.currentData())
        if cert.documento:
            self.storage.upsert_empresa(
                cnpj=cert.documento,
                razao_social=cert.titular,
                pfx_path=pfx,
                uf=uf,
                ambiente=amb,
                valido_ate=cert.valido_ate.isoformat(),
                serial_number=cert.serial_number,
                ativa=True,
                senha=senha,
                salvar_senha=True,
                pfx_blob=cert.pfx_bytes,
                pfx_nome=Path(pfx).name,
            )
            self.storage.set_config("last_empresa_cnpj", cert.documento)

        self._apply_loaded_cert(cert)
        self._refresh_empresas_ui(select_cnpj=cert.documento)

    def _apply_loaded_cert(self, cert: CertificadoA1) -> None:
        self.certificado = cert
        self._save_current_config()
        status_validade = "EXPIRADO!" if cert.expirado else f"Válido ({cert.dias_restantes} dias restantes)"
        color = "#ef4444" if cert.expirado else "#10b981"
        self.lbl_cert_status.setText(
            f"Certificado OK (SQLite) | Titular: {cert.titular} | CNPJ/CPF: {cert.documento or 'N/A'} | "
            f"Validade: {cert.valido_ate.strftime('%d/%m/%Y')} ({status_validade})"
        )
        self.lbl_cert_status.setStyleSheet(f"color: {color}; font-weight: 600;")
        if cert.documento and not self.ed_org_cnpj.text().strip():
            self.ed_org_cnpj.setText(cert.documento)

        self._append_log("OK", f"Certificado carregado: {cert.titular} ({cert.documento})")
        self._refresh_nsu_labels()
        self._refresh_documents_table()

    # =========================================================================
    # Tab 2: Multi-Empresas & Certificados (armazenados no SQLite)
    # =========================================================================
    def _refresh_empresas_ui(self, select_cnpj: str = "") -> None:
        empresas = self.storage.list_empresas()

        self.cb_empresas.blockSignals(True)
        self.cb_empresas.clear()
        self.cb_empresas.addItem("-- Selecione ou cadastre uma empresa --", "")
        for emp in empresas:
            prefixo = "[ATIVA]" if emp.get("ativa") else "[INATIVA]"
            nome = emp.get("apelido") or emp.get("razao_social") or emp.get("cnpj")
            self.cb_empresas.addItem(f"{prefixo} {emp['cnpj']} - {nome} ({emp['uf']})", emp["cnpj"])
        target_cnpj = select_cnpj or (self.certificado.documento if self.certificado else self.storage.get_config("last_empresa_cnpj", ""))
        if target_cnpj:
            idx = self.cb_empresas.findData(target_cnpj)
            if idx >= 0:
                self.cb_empresas.setCurrentIndex(idx)
        self.cb_empresas.blockSignals(False)

        # Atualiza filtro de empresas na aba Documentos
        if hasattr(self, "cb_filter_emp"):
            cur_emp_flt = self.cb_filter_emp.currentData()
            self.cb_filter_emp.blockSignals(True)
            self.cb_filter_emp.clear()
            self.cb_filter_emp.addItem("Todas as Empresas", "")
            for emp in empresas:
                nome = emp.get("apelido") or emp.get("razao_social") or emp["cnpj"]
                self.cb_filter_emp.addItem(f"{emp['cnpj']} - {nome}", emp["cnpj"])
            idx_f = self.cb_filter_emp.findData(cur_emp_flt)
            self.cb_filter_emp.setCurrentIndex(idx_f if idx_f >= 0 else 0)
            self.cb_filter_emp.blockSignals(False)

        self.tbl_empresas.setRowCount(len(empresas))
        for r, emp in enumerate(empresas):
            pfx_size = int(emp.get("pfx_size") or 0)
            blob_txt = f"Sim ({max(1, pfx_size // 1024)} KB)" if pfx_size > 0 else "Não"
            nome_disp = emp.get("razao_social", "")
            if emp.get("apelido"):
                nome_disp = f"{emp['apelido']} ({nome_disp})"
            val_str = (emp.get("valido_ate") or "")[:10]
            amb_str = "1 - Prod" if int(emp.get("ambiente", 1)) == 1 else "2 - Homol"
            vals = [
                "Sim" if emp.get("ativa") else "Não",
                emp.get("cnpj", ""),
                nome_disp,
                emp.get("uf", "SP"),
                amb_str,
                val_str,
                blob_txt,
                "Sim (DPAPI)" if emp.get("senha_enc") else "Não",
                emp.get("pfx_nome") or emp.get("pfx_path", ""),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c == 0:
                    item.setForeground(QColor("#10b981") if emp.get("ativa") else QColor("#94a3b8"))
                elif c == 6:
                    item.setForeground(QColor("#38bdf8") if pfx_size > 0 else QColor("#f59e0b"))
                self.tbl_empresas.setItem(r, c, item)

    def _on_empresa_combo_changed(self) -> None:
        cnpj = str(self.cb_empresas.currentData() or "")
        if not cnpj:
            return
        emp = self.storage.get_empresa(cnpj)
        if not emp:
            return
        self.ed_pfx.setText(emp.get("pfx_path", "") or emp.get("pfx_nome", ""))
        self.cb_uf.setCurrentText(emp.get("uf", "SP"))
        idx_a = self.cb_amb.findData(int(emp.get("ambiente", 1)))
        if idx_a >= 0:
            self.cb_amb.setCurrentIndex(idx_a)
        self.storage.set_config("last_empresa_cnpj", cnpj)

        senha_salva = self.storage.get_empresa_senha(cnpj)
        if senha_salva is not None:
            self.ed_senha.setText(senha_salva)
            try:
                cert = self.storage.load_empresa_certificado(cnpj, senha_override=senha_salva)
                self._apply_loaded_cert(cert)
            except CertificadoError as exc:
                self.certificado = None
                self.lbl_cert_status.setText(f"Erro ao carregar empresa {cnpj}: {exc}")
                self.lbl_cert_status.setStyleSheet("color: #ef4444; font-weight: 600;")
        else:
            self.ed_senha.clear()
            self.certificado = None
            self.lbl_cert_status.setText(f"Empresa selecionada: {emp.get('razao_social')} ({cnpj}). Informe a senha e clique em Carregar.")
            self.lbl_cert_status.setStyleSheet("color: #f59e0b; font-weight: 600;")

    def _on_browse_emp_pfx(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecionar Certificado Digital A1", "", "Certificado PKCS#12 (*.pfx *.p12)"
        )
        if path:
            self.ed_emp_pfx.setText(path)

    def _on_save_empresa(self) -> None:
        pfx = self.ed_emp_pfx.text().strip()
        senha = self.ed_emp_senha.text()
        if not pfx:
            QMessageBox.warning(self, "Atenção", "Selecione o arquivo .pfx/.p12 da empresa.")
            return
        try:
            cert = carregar_certificado_pfx(pfx, senha)
        except CertificadoError as exc:
            QMessageBox.critical(self, "Erro no Certificado", str(exc))
            return
        if not cert.documento:
            QMessageBox.warning(self, "Atenção", "Não foi possível extrair o CNPJ/CPF deste certificado.")
            return

        uf = self.cb_emp_uf.currentText()
        amb = int(self.cb_emp_amb.currentData())
        self.storage.upsert_empresa(
            cnpj=cert.documento,
            razao_social=cert.titular,
            pfx_path=pfx,
            uf=uf,
            ambiente=amb,
            apelido=self.ed_emp_apelido.text().strip(),
            valido_ate=cert.valido_ate.isoformat(),
            serial_number=cert.serial_number,
            ativa=self.chk_emp_ativa.isChecked(),
            senha=senha,
            salvar_senha=self.chk_emp_save_pwd.isChecked(),
            pfx_blob=cert.pfx_bytes,
            pfx_nome=Path(pfx).name,
        )
        self.ed_pfx.setText(pfx)
        self.ed_senha.setText(senha)
        self.cb_uf.setCurrentText(uf)
        idx_a = self.cb_amb.findData(amb)
        if idx_a >= 0:
            self.cb_amb.setCurrentIndex(idx_a)
        self._apply_loaded_cert(cert)
        self._refresh_empresas_ui(select_cnpj=cert.documento)
        QMessageBox.information(
            self,
            "Empresa Salva no SQLite",
            f"Empresa e certificado gravados no banco SQLite:\n{cert.titular}\nCNPJ/CPF: {cert.documento}",
        )

    def _get_selected_empresa_cnpj(self) -> str:
        row = self.tbl_empresas.currentRow()
        if row < 0:
            return ""
        item = self.tbl_empresas.item(row, 1)
        return item.text().strip() if item else ""

    def _on_empresa_table_clicked(self) -> None:
        cnpj = self._get_selected_empresa_cnpj()
        if not cnpj:
            return
        emp = self.storage.get_empresa(cnpj)
        if not emp:
            return
        self.ed_emp_pfx.setText(emp.get("pfx_path", "") or emp.get("pfx_nome", ""))
        self.ed_emp_apelido.setText(emp.get("apelido", ""))
        self.cb_emp_uf.setCurrentText(emp.get("uf", "SP"))
        idx_a = self.cb_emp_amb.findData(int(emp.get("ambiente", 1)))
        if idx_a >= 0:
            self.cb_emp_amb.setCurrentIndex(idx_a)
        self.chk_emp_ativa.setChecked(bool(emp.get("ativa")))
        senha = self.storage.get_empresa_senha(cnpj)
        self.ed_emp_senha.setText(senha or "")
        self.chk_emp_save_pwd.setChecked(bool(emp.get("senha_enc")))

        idx_cb = self.cb_empresas.findData(cnpj)
        if idx_cb >= 0:
            self.cb_empresas.setCurrentIndex(idx_cb)

    def _on_toggle_empresa_ativa(self) -> None:
        cnpj = self._get_selected_empresa_cnpj()
        if not cnpj:
            QMessageBox.information(self, "Empresas", "Selecione uma empresa na tabela.")
            return
        emp = self.storage.get_empresa(cnpj)
        if emp:
            self.storage.set_empresa_ativa(cnpj, not bool(emp.get("ativa")))
            self._refresh_empresas_ui(select_cnpj=cnpj)

    def _on_delete_empresa(self) -> None:
        cnpj = self._get_selected_empresa_cnpj()
        if not cnpj:
            QMessageBox.information(self, "Empresas", "Selecione uma empresa na tabela.")
            return
        resp = QMessageBox.question(
            self,
            "Confirmar Remoção",
            f"Remover o cadastro da empresa {cnpj}?\n(Os XMLs já baixados e o histórico no banco serão mantidos.)",
        )
        if resp == QMessageBox.Yes:
            self.storage.delete_empresa(cnpj)
            if self.certificado and self.certificado.documento == cnpj:
                self.certificado = None
                self.lbl_cert_status.setText("Nenhum certificado carregado.")
                self.lbl_cert_status.setStyleSheet("color: #f59e0b; font-weight: 600;")
            self._refresh_empresas_ui()

    # =========================================================================
    # Tab 1: Download SEFAZ
    # =========================================================================
    def _refresh_nsu_labels(self) -> None:
        if not self.certificado or not self.certificado.documento:
            return
        cnpj = self.certificado.documento
        amb = int(self.cb_amb.currentData())

        for servico, lbl in (("nfe", self.lbl_nsu_nfe), ("cte", self.lbl_nsu_cte)):
            st = self.storage.get_nsu_state(cnpj, amb, servico)
            rem = self.storage.get_remaining_cooldown_seconds(cnpj, amb, servico)
            cd_txt = f"{max(1, rem // 60)} min" if rem > 0 else "Livre"
            cnt_1h, _ = self.storage.count_recent_queries(cnpj, amb, servico, "consCh")
            lbl.setText(
                f"ultNSU: {st['ult_nsu']} | maxNSU: {st['max_nsu']} | "
                f"Cooldown: {cd_txt} | Chaves 1h: {cnt_1h}/18"
            )

    def _on_set_nsu(self, servico: str) -> None:
        if not self.certificado or not self.certificado.documento:
            QMessageBox.warning(self, "Atenção", "Carregue o certificado digital primeiro.")
            return
        raw = re.sub(r"\D", "", self.ed_custom_nsu.text()) or "0"
        nsu_fmt = raw.zfill(15)[-15:]
        amb = int(self.cb_amb.currentData())
        self.storage.update_nsu_state(
            self.certificado.documento, amb, servico, nsu_fmt, nsu_fmt, cooldown_minutes=0
        )
        self._refresh_nsu_labels()
        self._append_log("INFO", f"NSU de {servico.upper()} ajustado manualmente para {nsu_fmt}.")

    def _parse_comp_filtro(self) -> Optional[set[str]]:
        raw_comp = self.ed_comp_filtro.text().strip()
        comp_set = {
            c.strip() for c in re.split(r"[,;\s]+", raw_comp) if re.fullmatch(r"\d{4}-\d{2}", c.strip())
        }
        if raw_comp and not comp_set:
            QMessageBox.warning(
                self,
                "Formato de Mês Inválido",
                "Use o formato AAAA-MM separado por vírgula (ex: 2026-10, 2026-11) ou deixe vazio.",
            )
            return None
        return comp_set

    def _on_start_download(self) -> None:
        if not self.certificado:
            QMessageBox.warning(self, "Atenção", "Carregue um certificado digital A1 válido antes de iniciar.")
            return
        if not self._algum_tipo_marcado():
            QMessageBox.warning(self, "Atenção", "Selecione pelo menos NF-e, CT-e ou NFC-e.")
            return
        comp_set = self._parse_comp_filtro()
        if comp_set is None:
            return

        target = EmpresaTarget(
            certificado=self.certificado,
            uf=self.cb_uf.currentText(),
            ambiente=int(self.cb_amb.currentData()),
            nome=self.certificado.titular,
        )
        self._launch_download_worker([target], comp_set)

    def _on_start_download_all(self) -> None:
        if not self._algum_tipo_marcado():
            QMessageBox.warning(self, "Atenção", "Selecione pelo menos NF-e, CT-e ou NFC-e.")
            return
        comp_set = self._parse_comp_filtro()
        if comp_set is None:
            return

        targets = self._carregar_targets_ativos()
        if not targets:
            return
        self._launch_download_worker(targets, comp_set)

    def _algum_tipo_marcado(self) -> bool:
        return (
            self.chk_nfe.isChecked()
            or self.chk_cte.isChecked()
            or self.chk_nfce_sae.isChecked()
        )

    def _carregar_targets_ativos(self) -> list[EmpresaTarget]:
        """Monta os targets das empresas ativas; lista vazia se nada puder ser carregado."""
        empresas = self.storage.list_empresas(apenas_ativas=True)
        if not empresas:
            QMessageBox.warning(
                self,
                "Sem Empresas Ativas",
                "Cadastre ao menos uma empresa ativa na aba '2. Empresas & Certificados'.",
            )
            return []

        targets: list[EmpresaTarget] = []
        for emp in empresas:
            cnpj = emp["cnpj"]
            senha = self.storage.get_empresa_senha(cnpj)
            if senha is None:
                pwd, ok = QInputDialog.getText(
                    self,
                    "Senha do Certificado",
                    f"Informe a senha do certificado de {emp['razao_social']} ({cnpj}):",
                    QLineEdit.Password,
                )
                if not ok:
                    continue
                senha = pwd
            try:
                cert = self.storage.load_empresa_certificado(cnpj, senha_override=senha)
                targets.append(
                    EmpresaTarget(
                        certificado=cert,
                        uf=emp.get("uf", "SP"),
                        ambiente=int(emp.get("ambiente", 1)),
                        nome=emp.get("apelido") or emp.get("razao_social") or cnpj,
                    )
                )
            except CertificadoError as exc:
                self._append_log("ERR", f"Falha ao abrir certificado de {cnpj}: {exc}")

        if not targets:
            QMessageBox.warning(self, "Atenção", "Nenhuma empresa pôde ser carregada para o lote.")
        return targets

    def _launch_download_worker(self, targets: list[EmpresaTarget], comp_set: set[str]) -> None:
        self._save_current_config()
        out_dir = self.ed_output.text().strip() or str(DEFAULT_OUTPUT_DIR)

        self.btn_start_dl.setEnabled(False)
        self.btn_start_all_dl.setEnabled(False)
        self.btn_stop_dl.setEnabled(True)

        self._sae_targets = targets
        self._parada_pedida = False
        if not (self.chk_nfe.isChecked() or self.chk_cte.isChecked()):
            self._launch_sae_worker()
            return

        self.download_worker = DownloadWorker(
            targets=targets,
            storage=self.storage,
            output_dir=out_dir,
            baixar_nfe=self.chk_nfe.isChecked(),
            baixar_cte=self.chk_cte.isChecked(),
            auto_manifestar=self.chk_manifest.isChecked(),
            manifest_evento=str(self.cb_manifest_evt.currentData()),
            ignorar_cooldown=self.chk_ignore_cooldown.isChecked(),
            competencias_filtro=comp_set,
            estrutura_pastas=str(self.cb_estrutura_pastas.currentData()),
        )
        self.download_worker.log_msg.connect(self._append_log)
        self.download_worker.progress_info.connect(self.lbl_dl_progress.setText)
        self.download_worker.nsu_updated.connect(self._on_nsu_updated)
        self.download_worker.finished_summary.connect(self._on_download_finished)
        self.download_worker.start()

    def _launch_sae_worker(self) -> None:
        self.sae_worker = NfceSaeWorker(
            targets=self._sae_targets,
            storage=self.storage,
            output_dir=self.ed_output.text().strip() or str(DEFAULT_OUTPUT_DIR),
            estrutura_pastas=str(self.cb_estrutura_pastas.currentData()),
        )
        self.sae_worker.log_msg.connect(self._append_log)
        self.sae_worker.progress_info.connect(self.lbl_dl_progress.setText)
        self.sae_worker.fila_atualizada.connect(self._refresh_documents_table)
        self.sae_worker.finished_summary.connect(self._on_sae_finished)
        self.sae_worker.start()

    def _on_stop_download(self) -> None:
        self._parada_pedida = True
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.request_stop()
        if self.sae_worker and self.sae_worker.isRunning():
            self.sae_worker.request_stop()
        self.lbl_dl_progress.setText("Solicitando parada...")

    def _on_nsu_updated(self) -> None:
        self._refresh_nsu_labels()
        self._refresh_documents_table()

    def _on_download_finished(self, summary: dict) -> None:
        chain_sae = self.chk_nfce_sae.isChecked() and not self._parada_pedida
        if not chain_sae:
            self.btn_start_dl.setEnabled(True)
            self.btn_start_all_dl.setEnabled(True)
            self.btn_stop_dl.setEnabled(False)
        self._refresh_nsu_labels()
        self._refresh_documents_table()
        msg = (
            f"Download finalizado ({summary.get('Empresas', 1)} empresa(s)) | "
            f"NF-e Entrada: {summary.get('NFe_Entrada', 0)} | "
            f"NF-e Saída: {summary.get('NFe_Saida', 0)} | "
            f"NFC-e Saída: {summary.get('NFCe_Saida', 0)} | CT-e: {summary.get('CTe', 0)} | "
            f"Eventos: {summary.get('Eventos', 0)} | Resumos: {summary.get('Resumos', 0)} | "
            f"Manifestações: {summary.get('Manifestacoes', 0)} | Erros: {summary.get('Erros', 0)}"
        )
        self._append_log("OK" if summary.get("Erros", 0) == 0 else "WARN", msg)
        if chain_sae:
            self._launch_sae_worker()

    def _on_sae_finished(self, summary: dict) -> None:
        self.btn_start_dl.setEnabled(True)
        self.btn_start_all_dl.setEnabled(True)
        self.btn_stop_dl.setEnabled(False)
        self._refresh_documents_table()
        msg = (
            f"NFC-e via SAE finalizado ({summary.get('Empresas', 0)} empresa(s)) | "
            f"Listadas: {summary.get('Listadas', 0)} | "
            f"Enfileiradas: {summary.get('Enfileiradas', 0)} | "
            f"Baixadas: {summary.get('NFCe_Saida', 0)} | "
            f"Eventos: {summary.get('Eventos', 0)} | "
            f"Fora do prazo: {summary.get('Fora_Prazo', 0)} | "
            f"Erros: {summary.get('Erros', 0)}"
        )
        self._append_log("OK" if summary.get("Erros", 0) == 0 else "WARN", msg)
        self.fila_widget.atualizar()

    def _append_log(self, level: str, message: str) -> None:
        self.txt_log.appendPlainText(f"[{level}] {message}")

    # =========================================================================
    # Tab 2: Documentos Baixados
    # =========================================================================
    def _refresh_documents_table(self) -> None:
        emp = str(self.cb_filter_emp.currentData() or "") if hasattr(self, "cb_filter_emp") else ""
        cat = self.cb_filter_cat.currentText()
        comp = self.cb_filter_comp.currentText()
        txt = self.ed_search.text().strip()

        # Atualiza opções de competência sem disparar loop de sinal
        comps = self.storage.list_competencias(emp)
        expected_items = ["Todas"] + comps
        current_items = [self.cb_filter_comp.itemText(i) for i in range(self.cb_filter_comp.count())]
        if current_items != expected_items:
            self.cb_filter_comp.blockSignals(True)
            self.cb_filter_comp.clear()
            self.cb_filter_comp.addItems(expected_items)
            idx = self.cb_filter_comp.findText(comp)
            self.cb_filter_comp.setCurrentIndex(idx if idx >= 0 else 0)
            self.cb_filter_comp.blockSignals(False)
            comp = self.cb_filter_comp.currentText()

        stats = self.storage.get_stats(emp)
        ent = stats.get("NFe_Entrada", {"qtd": 0, "total": 0.0})
        sai_nfe = stats.get("NFe_Saida", {"qtd": 0, "total": 0.0})
        sai_nfce = stats.get("NFCe_Saida", {"qtd": 0, "total": 0.0})
        sai = {
            "qtd": sai_nfe["qtd"] + sai_nfce["qtd"],
            "total": sai_nfe["total"] + sai_nfce["total"],
        }
        cte = stats.get("CTe", {"qtd": 0, "total": 0.0})
        evt_qtd = stats.get("Eventos", {}).get("qtd", 0) + stats.get("Resumos", {}).get("qtd", 0)

        self.lbl_kpi_entrada.setText(f"{ent['qtd']} (R$ {ent['total']:,.2f})")
        self.lbl_kpi_saida.setText(f"{sai['qtd']} (R$ {sai['total']:,.2f})")
        self.lbl_kpi_cte.setText(f"{cte['qtd']} (R$ {cte['total']:,.2f})")
        self.lbl_kpi_eventos.setText(f"{evt_qtd}")

        docs = self.storage.list_documentos(empresa_cnpj=emp, categoria=cat, texto=txt, competencia=comp)
        self._current_docs = docs
        self.tbl_docs.setRowCount(len(docs))
        for r, d in enumerate(docs):
            man_txt = d.get("manifesto_evento") or ("Sim" if d.get("manifestado") else "-")
            vals = [
                d.get("categoria", ""),
                d.get("modelo", ""),
                d.get("numero", ""),
                d.get("serie", ""),
                (d.get("dh_emi") or "")[:19],
                f"{d.get('emit_cnpj', '')} - {d.get('emit_nome', '')}".strip(" -"),
                f"{d.get('dest_cnpj', '')} - {d.get('dest_nome', '')}".strip(" -"),
                f"{float(d.get('valor') or 0):,.2f}",
                man_txt,
                d.get("chave", ""),
            ]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if c == 0:
                    if val in ("NFe_Saida", "NFCe_Saida"):
                        item.setForeground(QColor("#34d399"))
                    elif val == "NFe_Entrada":
                        item.setForeground(QColor("#38bdf8"))
                    elif val == "CTe":
                        item.setForeground(QColor("#c084fc"))
                    elif val == "Resumos":
                        item.setForeground(QColor("#fbbf24"))
                self.tbl_docs.setItem(r, c, item)

    def _get_cert_for_cnpj(self, target_cnpj: str) -> Optional[CertificadoA1]:
        if self.certificado and (not target_cnpj or self.certificado.documento == target_cnpj):
            return self.certificado
        try:
            return self.storage.load_empresa_certificado(target_cnpj)
        except CertificadoError:
            return None

    def _on_manifest_selected(self, tp_evento: str) -> None:
        rows = sorted({idx.row() for idx in self.tbl_docs.selectedIndexes()})
        if not rows:
            QMessageBox.information(self, "Info", "Selecione uma ou mais NF-es na tabela.")
            return

        amb_default = int(self.cb_amb.currentData())
        ok_cnt = 0
        clients_cache: dict[str, tuple[CertificadoA1, SefazClient, int]] = {}

        for r in rows:
            doc = self._current_docs[r]
            ch = doc.get("chave", "")
            if len(ch) != 44 or ch[20:22] != "55":
                continue
            doc_emp = doc.get("empresa_cnpj", "") or (self.certificado.documento if self.certificado else "")
            if not doc_emp:
                continue
            if doc_emp not in clients_cache:
                cert = self._get_cert_for_cnpj(doc_emp)
                if cert is None:
                    self._append_log("WARN", f"Certificado da empresa {doc_emp} não está carregado/salvo para manifestar {ch}.")
                    continue
                emp_row = self.storage.get_empresa(doc_emp)
                emp_amb = int(emp_row["ambiente"]) if emp_row else amb_default
                clients_cache[doc_emp] = (cert, SefazClient(cert), emp_amb)

            cert, client, emp_amb = clients_cache[doc_emp]
            try:
                res = client.enviar_manifestacao(cert.documento, ch, tp_evento, emp_amb)
                if res.c_stat_evento in ("135", "136", "573"):
                    self.storage.mark_manifestado(ch, tp_evento)
                    ok_cnt += 1
                    self._append_log("OK", f"[{cert.documento}] Manifestação {tp_evento} em {ch}: {res.x_motivo_evento}")
                else:
                    self._append_log("WARN", f"[{cert.documento}] Manifestação {tp_evento} em {ch}: cStat={res.c_stat_evento} ({res.x_motivo_evento})")
            except Exception as exc:
                self._append_log("ERR", f"[{cert.documento}] Erro ao manifestar {ch}: {exc}")

        self._refresh_documents_table()
        QMessageBox.information(self, "Manifestação", f"Manifestação processada em {ok_cnt} documento(s).")

    def _on_open_selected_xml(self) -> None:
        row = self.tbl_docs.currentRow()
        if row < 0 or row >= len(self._current_docs):
            return
        doc = self._current_docs[row]
        path = doc.get("arquivo_path", "")
        if path and os.path.exists(path):
            os.startfile(path)  # type: ignore[attr-defined]
            return
        xml_bytes = self.storage.get_documento_xml_bytes(doc.get("doc_key", ""))
        if xml_bytes and path:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(xml_bytes)
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _on_export_excel(self) -> None:
        if not self._current_docs:
            QMessageBox.information(self, "Exportar", "Nenhum documento filtrado para exportar.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Salvar Planilha Excel", "documentos_fiscais.xlsx", "Excel (*.xlsx)")
        if path:
            self.storage.export_to_excel(self._current_docs, path)
            QMessageBox.information(self, "Exportado", f"Arquivo salvo em:\n{path}")

    def _on_open_output_folder(self) -> None:
        out = Path(self.ed_output.text().strip() or DEFAULT_OUTPUT_DIR)
        out.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out))  # type: ignore[attr-defined]

    # =========================================================================
    # Tab 3: Consulta por Chave / NF-e Saída
    # =========================================================================
    def _on_import_keys_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Importar Chaves de Acesso",
            "",
            "Arquivos Suportados (*.txt *.csv *.xls *.xlsx);;Todos (*.*)",
        )
        if not path:
            return
        chaves, numeros = extrair_chaves_e_numeros_planilha(path)
        if chaves:
            self.txt_chaves.setPlainText("\n".join(sorted(chaves)))
            QMessageBox.information(self, "Importado", f"{len(chaves)} chave(s) de 44 dígitos encontradas.")
        else:
            QMessageBox.warning(
                self,
                "Sem Chaves de 44 Dígitos",
                f"Nenhuma chave de 44 dígitos foi encontrada no arquivo (encontrados {len(numeros)} números de NF).\n"
                "Dica: Para conciliar livros que possuem apenas Número da NF (como modelo P1/P2), utilize a Aba 4.",
            )

    def _on_query_keys(self) -> None:
        if not self.certificado:
            QMessageBox.warning(self, "Atenção", "Carregue o certificado digital primeiro.")
            return
        raw_text = self.txt_chaves.toPlainText()
        chaves = sorted(set(re.findall(r"\b\d{44}\b", raw_text)))
        if not chaves:
            QMessageBox.warning(self, "Atenção", "Informe pelo menos uma chave válida de 44 dígitos.")
            return

        self.tbl_keys.setRowCount(0)
        self.btn_query_keys.setEnabled(False)
        self.key_worker = KeyQueryWorker(
            certificado=self.certificado,
            storage=self.storage,
            output_dir=self.ed_output.text().strip() or DEFAULT_OUTPUT_DIR,
            uf=self.cb_uf.currentText(),
            ambiente=int(self.cb_amb.currentData()),
            chaves=chaves,
            auto_manifestar=True,
            estrutura_pastas=str(self.cb_estrutura_pastas.currentData()),
        )
        self.key_worker.log_msg.connect(self._append_log)
        self.key_worker.key_result.connect(self._on_key_result_row)
        self.key_worker.finished_all.connect(self._on_keys_finished)
        self.key_worker.start()

    def _on_key_result_row(self, res: dict) -> None:
        r = self.tbl_keys.rowCount()
        self.tbl_keys.insertRow(r)
        self.tbl_keys.setItem(r, 0, QTableWidgetItem(res.get("chave", "")))
        self.tbl_keys.setItem(r, 1, QTableWidgetItem(res.get("tipo", "")))
        self.tbl_keys.setItem(r, 2, QTableWidgetItem(res.get("status", "")))
        self.tbl_keys.setItem(r, 3, QTableWidgetItem(res.get("detalhe", "")))

    def _on_keys_finished(self) -> None:
        self.btn_query_keys.setEnabled(True)
        self._refresh_documents_table()

    # ---- Extração de Chaves de Saída + Raspagem Assistida SEFAZ-SP ----
    def _on_load_saida_eventos(self) -> None:
        if not self.certificado or not self.certificado.documento:
            QMessageBox.warning(self, "Atenção", "Carregue a empresa/certificado primeiro.")
            return
        raw_mes = self.ed_saida_mes.text().strip()
        comps = {c.strip() for c in re.split(r"[,;\s]+", raw_mes) if c.strip()}
        min_nnf_digits = re.sub(r"\D", "", self.ed_saida_min_nnf.text())
        min_nnf = int(min_nnf_digits) if min_nnf_digits else 0

        items = self.storage.list_chaves_saida_eventos(
            empresa_cnpj=self.certificado.documento,
            competencias=comps,
            min_nnf=min_nnf,
            apenas_sem_xml=True,
        )
        if not items:
            QMessageBox.information(
                self,
                "Chaves de Saída",
                "Nenhuma chave de NF-e de saída pendente foi encontrada nos Eventos para este filtro.",
            )
            return

        chaves = [it["chave"] for it in items]
        self.txt_chaves.setPlainText("\n".join(chaves))
        self._portal_queue = chaves
        self._portal_idx = 0
        self._update_portal_queue_button()
        self.tbl_keys.setRowCount(0)
        for it in items:
            self._on_key_result_row(
                {
                    "chave": it["chave"],
                    "tipo": "NF-e Saída (Evento)",
                    "status": f"NF {it['nnf']} ({it['aamm']})",
                    "detalhe": f"Eventos: {it['eventos']}",
                }
            )
        QMessageBox.information(
            self,
            "Chaves Carregadas",
            f"{len(chaves)} chave(s) de NF-e Saída pendentes carregadas dos Eventos do DistDFe.\n"
            "Clique em 'Abrir Navegador c/ Certificado' para baixar no Portal SEFAZ-SP resolvendo o CAPTCHA.",
        )

    def _update_portal_queue_button(self) -> None:
        total = len(self._portal_queue)
        pos = min(self._portal_idx + 1, total) if total > 0 and self._portal_idx < total else total
        self.btn_fill_next_key.setText(f"Preencher Próxima Chave da Fila ({pos}/{total})")

    def _on_open_portal_browser(self) -> None:
        if not self.certificado:
            QMessageBox.warning(self, "Atenção", "Carregue o certificado digital primeiro.")
            return
        if self.portal_worker and self.portal_worker.isRunning():
            QMessageBox.information(self, "Portal", "O navegador assistido já está aberto.")
            return

        raw_text = self.txt_chaves.toPlainText()
        chaves = [ch for ch in dict.fromkeys(re.findall(r"\b\d{44}\b", raw_text))]
        if chaves:
            self._portal_queue = chaves
            self._portal_idx = 0
        self._update_portal_queue_button()

        url = str(self.cb_portal_url.currentData())
        out_dir = self.ed_output.text().strip() or str(DEFAULT_OUTPUT_DIR)

        self.btn_open_portal.setEnabled(False)
        self.btn_fill_next_key.setEnabled(True)
        self.btn_capture_portal.setEnabled(True)
        self.btn_close_portal.setEnabled(True)
        self.lbl_portal_status.setText("Navegador aberto (aguardando você resolver o CAPTCHA)...")
        self.lbl_portal_status.setStyleSheet("color: #38bdf8; font-weight: 600;")

        self.portal_worker = PortalAssistidoWorker(
            certificado=self.certificado,
            storage=self.storage,
            output_dir=out_dir,
            start_url=url,
            ambiente=int(self.cb_amb.currentData()),
            estrutura_pastas=str(self.cb_estrutura_pastas.currentData()),
        )
        self.portal_worker.log_msg.connect(self._on_portal_log)
        self.portal_worker.doc_captured.connect(self._on_portal_doc_captured)
        self.portal_worker.download_completed.connect(self._on_portal_download_completed)
        self.portal_worker.browser_closed.connect(self._on_portal_browser_closed)
        self.portal_worker.start()

        if self._portal_queue:
            self._on_fill_next_portal_key()

    def _on_fill_next_portal_key(self) -> None:
        if not self.portal_worker or not self.portal_worker.isRunning():
            return
        raw_text = self.txt_chaves.toPlainText()
        chaves = [ch for ch in dict.fromkeys(re.findall(r"\b\d{44}\b", raw_text))]
        if chaves and chaves != self._portal_queue:
            self._portal_queue = chaves
            self._portal_idx = 0

        if not self._portal_queue or self._portal_idx >= len(self._portal_queue):
            self.lbl_portal_status.setText("Fila de chaves concluída!")
            self._update_portal_queue_button()
            return

        ch = self._portal_queue[self._portal_idx]
        QGuiApplication.clipboard().setText(ch)
        self.portal_worker.request_fill_key(ch)
        self.lbl_portal_status.setText(f"Chave {self._portal_idx + 1}/{len(self._portal_queue)} pronta ({ch[-10:]}) — resolva o CAPTCHA")
        self._portal_idx += 1
        self._update_portal_queue_button()

    def _on_portal_doc_captured(self, info: dict) -> None:
        self._on_key_result_row(info)
        self._refresh_documents_table()

    def _on_portal_download_completed(self) -> None:
        self._refresh_documents_table()
        if self.chk_portal_auto_next.isChecked() and self._portal_idx < len(self._portal_queue):
            self._on_fill_next_portal_key()

    def _on_portal_log(self, level: str, msg: str) -> None:
        self._append_log(level, msg)
        self.lbl_portal_status.setText(msg)

    def _on_capture_portal_page(self) -> None:
        if self.portal_worker and self.portal_worker.isRunning():
            self.portal_worker.request_capture_page()

    def _on_close_portal_browser(self) -> None:
        if self.portal_worker and self.portal_worker.isRunning():
            self.portal_worker.request_close()
            self.lbl_portal_status.setText("Fechando navegador...")

    def _on_portal_browser_closed(self) -> None:
        self.btn_open_portal.setEnabled(True)
        self.btn_fill_next_key.setEnabled(False)
        self.btn_capture_portal.setEnabled(False)
        self.btn_close_portal.setEnabled(False)
        self.lbl_portal_status.setText("Navegador fechado.")
        self.lbl_portal_status.setStyleSheet("color: #94a3b8; font-weight: 600;")

    # =========================================================================
    # Tab 4: Organizador & Conciliação Local
    # =========================================================================
    def _on_browse_org_src(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Origem dos XMLs")
        if folder:
            self.ed_org_src.setText(folder)

    def _on_browse_sheet(self, target_edit: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecionar Planilha Fiscal", "", "Planilhas (*.xls *.xlsx *.csv);;Todos (*.*)"
        )
        if path:
            target_edit.setText(path)

    def _on_run_organize(self) -> None:
        src = self.ed_org_src.text().strip()
        if not src:
            QMessageBox.warning(self, "Atenção", "Selecione a pasta de origem com os XMLs.")
            return
        cnpj = re.sub(r"\D", "", self.ed_org_cnpj.text())
        if not cnpj and self.certificado:
            cnpj = self.certificado.documento
        out = self.ed_output.text().strip() or str(DEFAULT_OUTPUT_DIR)

        self.btn_run_org.setEnabled(False)
        self.pb_org.setValue(0)
        self.txt_org_report.clear()

        self.org_worker = OrganizeWorker(
            source_dir=src,
            output_dir=out,
            empresa_cnpj=cnpj,
            storage=self.storage,
            ambiente=int(self.cb_amb.currentData()),
            planilha_entradas=self.ed_plan_ent.text().strip(),
            planilha_saidas=self.ed_plan_sai.text().strip(),
            estrutura_pastas=str(self.cb_estrutura_pastas.currentData()),
        )
        self.org_worker.progress.connect(self._on_org_progress)
        self.org_worker.finished_result.connect(self._on_org_finished)
        self.org_worker.failed.connect(self._on_org_failed)
        self.org_worker.start()

    def _on_org_progress(self, cur: int, tot: int, name: str) -> None:
        if tot > 0:
            self.pb_org.setMaximum(tot)
            self.pb_org.setValue(cur)

    def _on_org_failed(self, err: str) -> None:
        self.btn_run_org.setEnabled(True)
        QMessageBox.critical(self, "Erro", err)

    def _on_org_finished(self, res: OrganizeResult) -> None:
        self.btn_run_org.setEnabled(True)
        self._refresh_documents_table()
        lines = [
            f"=== RESUMO DA ORGANIZAÇÃO LOCAL ===",
            f"Total de arquivos XML lidos: {res.total_xmls}",
            f"Classificação por categoria: {res.classificados}",
            f"Erros de leitura: {len(res.erros)}",
        ]
        if res.chaves_entradas_planilha:
            lines.append(
                f"\n[Livro Entradas] Notas na planilha: {res.chaves_entradas_planilha} | "
                f"Faltantes nos XMLs ({len(res.faltantes_entradas)}): {res.faltantes_entradas[:50]}"
            )
        if res.chaves_saidas_planilha:
            lines.append(
                f"[Livro Saídas] Notas na planilha: {res.chaves_saidas_planilha} | "
                f"Faltantes nos XMLs ({len(res.faltantes_saidas)}): {res.faltantes_saidas[:50]}"
            )
        if res.erros:
            lines.append("\nPrimeiros erros:\n" + "\n".join(res.erros[:20]))
        self.txt_org_report.setPlainText("\n".join(lines))
