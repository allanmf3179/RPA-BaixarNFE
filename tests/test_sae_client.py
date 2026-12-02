from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from src.sae_client import (
    build_download_soap,
    build_listagem_soap,
    parse_download_response,
    parse_listagem_response,
)
from src.sefaz_client import SefazClientError

NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"

XSD_DIR = Path(__file__).parent / "fixtures" / "sae_xsd"

NS = "http://www.portalfiscal.inf.br/nfe"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"

_ENVELOPE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    'xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
    "<soap12:Body>{corpo}</soap12:Body></soap12:Envelope>"
)

_NFE = (
    f'<NFe xmlns="{NS}"><infNFe Id="NFe{NFCE_SP}" versao="4.00"><ide><cUF>35</cUF></ide></infNFe>'
    f'<Signature xmlns="{NS_DS}"><SignedInfo><Reference URI="#NFe{NFCE_SP}"/></SignedInfo>'
    "<SignatureValue>AAAA</SignatureValue></Signature></NFe>"
)

_EVENTO = (
    f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="ID110111{NFCE_SP}01">'
    "<tpEvento>110111</tpEvento></infEvento></evento>"
)


def _valida(xsd_nome: str, envelope: bytes, raiz: str) -> None:
    schema = etree.XMLSchema(etree.parse(str(XSD_DIR / xsd_nome)))
    no = etree.fromstring(envelope).xpath(f"//*[local-name()='{raiz}']")[0]
    schema.assertValid(etree.fromstring(etree.tostring(no)))


def _ret_listagem(c_stat: str, motivo: str, chaves: list[str], ult: str = "") -> bytes:
    itens = "".join(f"<chNFCe>{c}</chNFCe>" for c in chaves)
    ult_xml = f"<dhEmisUltNfce>{ult}</dhEmisUltNfce>" if ult else ""
    corpo = (
        f'<retNfceListagemChaves xmlns="{NS}" versao="1.00"><tpAmb>1</tpAmb>'
        f"<verAplic>SP_NFCE_1.0</verAplic><dhReq>2026-10-21T10:00:00</dhReq>"
        f"<cStat>{c_stat}</cStat><xMotivo>{motivo}</xMotivo>{itens}{ult_xml}"
        "</retNfceListagemChaves>"
    )
    return _ENVELOPE.format(corpo=corpo).encode("utf-8")


def _ret_download(c_stat: str, nfe: bool, eventos: int, filho_evento: str = _EVENTO) -> bytes:
    proc = ""
    if nfe:
        proc += (
            '<nfeProc versao="4.00"><dhInc>2026-10-01T10:00:00-03:00</dhInc>'
            f"<nProt>135260000001234</nProt>{_NFE}</nfeProc>"
        )
    for i in range(eventos):
        proc += (
            f'<procEventoNFe versao="1.00"><dhInc>2026-10-02T11:00:0{i}-03:00</dhInc>'
            f"<nProt>135260000009999</nProt>{filho_evento}</procEventoNFe>"
        )
    proc_xml = f"<proc>{proc}</proc>" if proc else ""
    corpo = (
        f'<retNfceDownloadXML xmlns="{NS}" versao="1.00"><tpAmb>1</tpAmb>'
        f"<verAplic>SP_NFCE_1.0</verAplic><dhReq>2026-10-21T10:00:00</dhReq>"
        f"<cStat>{c_stat}</cStat><xMotivo>motivo</xMotivo>{proc_xml}</retNfceDownloadXML>"
    )
    return _ENVELOPE.format(corpo=corpo).encode("utf-8")


def _soap_fault(texto: str) -> bytes:
    corpo = (
        "<soap12:Fault><soap12:Code><soap12:Value>soap12:Receiver</soap12:Value></soap12:Code>"
        f'<soap12:Reason><soap12:Text xml:lang="pt">{texto}</soap12:Text></soap12:Reason></soap12:Fault>'
    )
    return _ENVELOPE.format(corpo=corpo).encode("utf-8")


def test_requisicao_listagem_valida_no_xsd():
    _valida("nfceListagemChaves_100.xsd", build_listagem_soap(1, "2026-10-01T00:00"), "nfceListagemChaves")
    _valida(
        "nfceListagemChaves_100.xsd",
        build_listagem_soap(2, "2026-10-01T00:00", "2026-10-31T23:59"),
        "nfceListagemChaves",
    )


def test_requisicao_download_valida_no_xsd():
    _valida("nfceDownloadXML_100.xsd", build_download_soap(1, NFCE_ALFA), "nfceDownloadXML")


def test_le_listagem_completa_incompleta_e_vazia():
    r = parse_listagem_response(_ret_listagem("100", "Consulta realizada com sucesso", [NFCE_SP, NFCE_SP_2]))
    assert (r.c_stat, r.chaves, r.dh_emis_ult_nfce) == ("100", [NFCE_SP, NFCE_SP_2], "")
    r = parse_listagem_response(_ret_listagem("101", "lista incompleta", [NFCE_SP], ult="2026-10-20T23:59:10"))
    assert (r.c_stat, r.dh_emis_ult_nfce) == ("101", "2026-10-20T23:59:10")
    assert parse_listagem_response(_ret_listagem("107", "sem registros", [])).chaves == []


def test_le_download_com_nfe_e_evento():
    r = parse_download_response(_ret_download("200", nfe=True, eventos=1))
    assert r.c_stat == "200" and r.n_prot == "135260000001234" and r.dh_inc == "2026-10-01T10:00:00-03:00"
    assert r.nfe_xml.startswith(b"<NFe") and len(r.eventos) == 1
    assert b"soap" not in r.nfe_xml and b"XMLSchema" not in r.nfe_xml
    assert r.eventos[0].evento_xml.startswith(b"<evento")
    assert r.eventos[0].n_prot == "135260000009999"


def test_le_download_rejeitado_e_sem_nfe():
    assert parse_download_response(_ret_download("207", nfe=False, eventos=0)).nfe_xml is None
    assert parse_download_response(_ret_download("200", nfe=False, eventos=1)).nfe_xml is None


def test_conta_proc_evento_sem_elemento_evento():
    outro = _EVENTO.replace("<evento ", "<eventoDesconhecido ").replace("</evento>", "</eventoDesconhecido>")
    r = parse_download_response(_ret_download("200", nfe=True, eventos=1, filho_evento=outro))
    assert r.eventos == []
    assert r.eventos_ignorados == 1


def test_resposta_que_nao_e_do_sae_levanta_erro():
    for corpo in (b"<html><body>403 Forbidden</body></html>", b"nao e xml", _soap_fault("Acesso negado")):
        with pytest.raises(SefazClientError):
            parse_download_response(corpo)
        with pytest.raises(SefazClientError):
            parse_listagem_response(corpo)
