import pytest

from src.chaves import decodificar, extrair_chaves, validar_dv

NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"
NFE55_SP = "35261007797579000376550010000001231000001234"
NFCE_DV_ERRADO = "35261007797579000376650010000001231000001238"


def test_extrai_chaves_de_texto_com_ruido():
    texto = f"NFe{NFCE_SP} lixo 123 {NFCE_ALFA};{NFCE_SP}\n|C100|0|1|{NFE55_SP}|"
    assert extrair_chaves(texto) == [NFCE_SP, NFCE_ALFA, NFE55_SP]


def test_nao_extrai_sequencia_maior_que_44():
    assert extrair_chaves("9" + NFCE_SP) == []
    assert extrair_chaves(NFCE_SP + "9") == []


def test_nao_extrai_letras_minusculas():
    assert extrair_chaves(NFCE_ALFA.lower()) == []


def test_valida_dv():
    assert validar_dv(NFCE_SP) and validar_dv(NFCE_ALFA) and validar_dv(NFE55_SP)
    assert not validar_dv(NFCE_DV_ERRADO)
    assert not validar_dv("123")


def test_decodifica():
    info = decodificar(NFCE_ALFA)
    assert (info.c_uf, info.aamm, info.cnpj, info.modelo, info.serie, info.numero) == (
        "35", "2610", "12ABC34501DE35", "65", 1, 123)
    with pytest.raises(ValueError):
        decodificar("abc")


def test_nao_aceita_digito_unicode():
    chave = "٣" + NFCE_SP[1:]
    assert extrair_chaves(chave) == []
    assert validar_dv(chave) is False
    with pytest.raises(ValueError):
        decodificar(chave)
