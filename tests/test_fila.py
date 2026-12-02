from src.storage import FiscalStorage

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"


def test_enfileirar_nao_duplica(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    assert st.enfileirar([NFCE_SP, NFCE_SP_2], CNPJ_EMPRESA, 1, "65", "sae", "listagem") == 2
    assert st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "colado") == 0
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP, NFCE_SP_2]


def test_mesma_chave_em_ambientes_diferentes(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    assert st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 2, "65", "sae", "listagem") == 1


def test_transicoes_e_contagem(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP, NFCE_SP_2, NFCE_ALFA], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    st.marcar_fila(NFCE_SP, 1, "baixado", "200", "ok")
    st.marcar_fila(NFCE_SP_2, 1, "erro", "205", "Chave não encontrada")
    assert st.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 1, "baixado": 1, "fora_prazo": 0, "erro": 1}
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_ALFA]
    linha = [l for l in st.listar_fila("sae", status="erro")][0]
    assert (linha["chave"], linha["c_stat"], linha["tentativas"]) == (NFCE_SP_2, "205", 1)


def test_reabrir_erros(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    st.marcar_fila(NFCE_SP, 1, "erro", "205", "x")
    assert st.reabrir_erros("sae", CNPJ_EMPRESA) == 1
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP]


def test_fila_sobrevive_a_reabertura(tmp_path):
    FiscalStorage(tmp_path / "f.db").enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    assert FiscalStorage(tmp_path / "f.db").contar_fila("sae")["pendente"] == 1
