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
