import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.storage import FiscalStorage
from src.ui.fila_widget import FilaWidget

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFE55_SP = "35261007797579000376550010000001231000001234"


def test_enfileirar_e_contadores(tmp_path):
    app = QApplication.instance() or QApplication([])
    st = FiscalStorage(tmp_path / "w.db")
    st.upsert_empresa(CNPJ_EMPRESA, "EMPRESA TESTE", uf="SP", ambiente=1)
    w = FilaWidget(st, lambda: f"{NFCE_SP}\n{NFE55_SP}", lambda: [], lambda: str(tmp_path),
                   lambda: "tipo_mes", lambda nivel, msg: None)
    relatorio = w.enfileirar_chaves()
    assert "1 chave(s) enfileirada(s)" in relatorio and "modelo diferente de 65: 1" in relatorio
    assert w.lbl_contadores.text() == "Pendentes: 1 | Baixadas: 0 | Fora do prazo: 0 | Erros: 0"
    assert w.tbl_fila.rowCount() == 1 and w.tbl_fila.item(0, 0).text() == NFCE_SP


def test_status_mostra_progresso_e_avisos(tmp_path):
    app = QApplication.instance() or QApplication([])
    st = FiscalStorage(tmp_path / "w.db")

    def novo_widget() -> FilaWidget:
        return FilaWidget(st, lambda: "", lambda: [], lambda: str(tmp_path), lambda: "tipo_mes",
                          lambda nivel, msg: None)

    w = novo_widget()
    w.mostrar_progresso("[Empresa 1/1] Empresa: 1/3 chave")
    assert w.lbl_status.text() == "[Empresa 1/1] Empresa: 1/3 chave"
    w.mostrar_aviso("WARN", "[SAE] Consumo indevido (656). Pausa de 5 min")
    assert w.lbl_status.text() == "[SAE] Consumo indevido (656). Pausa de 5 min"
    w.mostrar_aviso("INFO", "nota baixada")
    assert w.lbl_status.text() == "[SAE] Consumo indevido (656). Pausa de 5 min"
    w._on_finalizado({})
    assert w.lbl_status.text() == "[SAE] Consumo indevido (656). Pausa de 5 min"

    sem_aviso = novo_widget()
    sem_aviso.mostrar_progresso("1/1 chave")
    sem_aviso.mostrar_aviso("OK", "baixada")
    sem_aviso._on_finalizado({})
    assert sem_aviso.lbl_status.text() == "Fila processada."
