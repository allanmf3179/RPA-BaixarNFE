from src.organizer import extrair_chaves_e_numeros_planilha
from src.sae_triagem import (
    MOTIVO_DV,
    MOTIVO_EMPRESA,
    MOTIVO_MODELO,
    MOTIVO_UF,
    triar_chaves_sae,
)
from src.storage import FiscalStorage
from src.xml_processor import parse_xml_document

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"
NFE55_SP = "35261007797579000376550010000001231000001234"
NFCE_RJ = "33261007797579000376650010000001231000001232"
NFCE_OUTRO_CNPJ = "35261011222333000181650010000001231000001233"
NFCE_DV_ERRADO = "35261007797579000376650010000001231000001238"


def _xml_nfce(chave: str) -> bytes:
    return (
        '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
        '<NFe xmlns="http://www.portalfiscal.inf.br/nfe">'
        f'<infNFe Id="NFe{chave}" versao="4.00">'
        "<ide><mod>65</mod><serie>1</serie><nNF>123</nNF>"
        "<dhEmi>2026-10-01T08:49:36-03:00</dhEmi><tpNF>1</tpNF></ide>"
        f"<emit><CNPJ>{CNPJ_EMPRESA}</CNPJ><xNome>EMITENTE TESTE</xNome></emit>"
        "<total><ICMSTot><vNF>10.00</vNF></ICMSTot></total>"
        "</infNFe></NFe>"
        '<protNFe versao="4.00"><infProt><nProt>135260000001234</nProt></infProt></protNFe>'
        "</nfeProc>"
    ).encode("utf-8")


def test_triagem_separa_por_motivo(tmp_path):
    st = FiscalStorage(tmp_path / "t.db")
    empresas = [{"cnpj": CNPJ_EMPRESA, "uf": "SP", "ambiente": 1}]
    texto = "\n".join([NFCE_SP, NFCE_SP_2, NFE55_SP, NFCE_RJ, NFCE_OUTRO_CNPJ, NFCE_DV_ERRADO, NFCE_SP])
    r = triar_chaves_sae(texto, empresas, st)
    assert r.aceitas == {(CNPJ_EMPRESA, 1): [NFCE_SP, NFCE_SP_2]}
    assert r.recusadas == {
        MOTIVO_MODELO: [NFE55_SP], MOTIVO_UF: [NFCE_RJ],
        MOTIVO_EMPRESA: [NFCE_OUTRO_CNPJ], MOTIVO_DV: [NFCE_DV_ERRADO]}
    assert r.ja_baixadas == []


def test_triagem_reconhece_ja_baixada(tmp_path):
    st = FiscalStorage(tmp_path / "t.db")
    empresas = [{"cnpj": CNPJ_EMPRESA, "uf": "SP", "ambiente": 1}]
    xml = _xml_nfce(NFCE_SP)
    parsed = parse_xml_document(xml)
    st.upsert_documento(parsed, "", CNPJ_EMPRESA, 1, xml_bytes=xml)
    r = triar_chaves_sae(NFCE_SP, empresas, st)
    assert r.ja_baixadas == [NFCE_SP]
    assert r.aceitas == {}


def test_importacao_txt_aceita_alfanumerica_e_sped(tmp_path):
    arq = tmp_path / "sped.txt"
    arq.write_text(f"|C100|1|0|F1|65|00|1|123|{NFCE_ALFA}|01102026|\n", encoding="utf-8")
    chaves, _ = extrair_chaves_e_numeros_planilha(arq)
    assert chaves == {NFCE_ALFA}
