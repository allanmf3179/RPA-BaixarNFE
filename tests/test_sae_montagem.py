from __future__ import annotations

import copy
import dataclasses
import re

import pytest
from lxml import etree

from src.sae_client import parse_download_response
from src.sae_montagem import montar_nfe_proc, montar_proc_evento
from src.xml_processor import parse_xml_document

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"

NS = "http://www.portalfiscal.inf.br/nfe"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"

_ENVELOPE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    'xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
    "<soap12:Body>{corpo}</soap12:Body></soap12:Envelope>"
)


def _nfe(chave: str, emitente: str = CNPJ_EMPRESA) -> str:
    return (
        f'<NFe xmlns="{NS}"><infNFe Id="NFe{chave}" versao="4.00">'
        "<ide><cUF>35</cUF><mod>65</mod><serie>1</serie><nNF>123</nNF>"
        "<dhEmi>2026-10-01T09:59:00-03:00</dhEmi><tpNF>1</tpNF></ide>"
        f"<emit><CNPJ>{emitente}</CNPJ><xNome>Empresa Teste</xNome></emit>"
        "<total><ICMSTot><vNF>10.00</vNF></ICMSTot></total></infNFe>"
        f'<Signature xmlns="{NS_DS}"><SignedInfo><Reference URI="#NFe{chave}"/></SignedInfo>'
        "<SignatureValue>AAAA</SignatureValue>"
        "<KeyInfo><X509Data><X509Certificate>BBBB</X509Certificate></X509Data></KeyInfo>"
        "</Signature></NFe>"
    ).replace(
        "<SignatureValue>",
        "<DigestValue>ZGlnZXN0b2RldGVzdGU=</DigestValue><SignatureValue>",
    )


def _evento(chave: str) -> str:
    return (
        f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="ID110111{chave}01">'
        f"<cOrgao>35</cOrgao><tpAmb>1</tpAmb><CNPJ>{CNPJ_EMPRESA}</CNPJ><chNFe>{chave}</chNFe>"
        "<dhEvento>2026-10-02T11:00:00-03:00</dhEvento><tpEvento>110111</tpEvento>"
        "<nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento>"
        "<detEvento versao=\"1.00\"><descEvento>Cancelamento</descEvento></detEvento>"
        "</infEvento></evento>"
    )


def _ret_download_assinado(
    chave: str,
    eventos: int = 0,
    com_nfe: bool = True,
    n_prot: str = "135260000001234",
    emitente: str = CNPJ_EMPRESA,
    filho_evento: str | None = None,
) -> bytes:
    """Resposta 200 do SAE. `filho_evento`, se dado, substitui o elemento `evento` de cada procEventoNFe."""
    proc = ""
    if com_nfe:
        proc += (
            '<nfeProc versao="4.00"><dhInc>2026-10-01T10:00:00-03:00</dhInc>'
            f"<nProt>{n_prot}</nProt>{_nfe(chave, emitente)}</nfeProc>"
        )
    for i in range(eventos):
        filho = _evento(chave) if filho_evento is None else filho_evento
        proc += (
            f'<procEventoNFe versao="1.00"><dhInc>2026-10-02T11:00:0{i}-03:00</dhInc>'
            f"<nProt>135260000005678</nProt>{filho}</procEventoNFe>"
        )
    corpo = (
        f'<retNfceDownloadXML xmlns="{NS}" versao="1.00"><tpAmb>1</tpAmb>'
        "<verAplic>SP_NFCE_1.0</verAplic><dhReq>2026-10-21T10:00:00</dhReq>"
        f"<cStat>200</cStat><xMotivo>motivo</xMotivo><proc>{proc}</proc></retNfceDownloadXML>"
    )
    return _ENVELOPE.format(corpo=corpo).encode("utf-8")


def test_nfe_proc_montado():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    doc = etree.fromstring(montar_nfe_proc(resp, NFCE_SP))
    assert etree.QName(doc).localname == "nfeProc" and doc.get("versao") == "4.00"
    assert [etree.QName(f).localname for f in doc] == ["NFe", "protNFe"]
    inf = doc.xpath("//*[local-name()='infProt']")[0]
    assert [etree.QName(f).localname for f in inf] == [
        "tpAmb", "verAplic", "chNFe", "dhRecbto", "nProt", "digVal", "cStat", "xMotivo"]
    valor = {etree.QName(f).localname: f.text for f in inf}
    assert valor["chNFe"] == NFCE_SP and valor["nProt"] == "135260000001234"
    assert valor["dhRecbto"] == "2026-10-01T10:00:00-03:00"
    assert valor["digVal"] == "ZGlnZXN0b2RldGVzdGU=" and valor["cStat"] == "100"
    assert valor["xMotivo"] == "Autorizado o uso da NF-e"


def test_nfe_original_nao_muda():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    nfe = etree.fromstring(montar_nfe_proc(resp, NFCE_SP))[0]
    copia = copy.deepcopy(nfe); etree.cleanup_namespaces(copia)
    assert etree.tostring(copia) == resp.nfe_xml


def test_nfe_proc_passa_pelo_leitor():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    p = parse_xml_document(montar_nfe_proc(resp, NFCE_SP), empresa_cnpj=CNPJ_EMPRESA)
    assert (p.categoria, p.chave, p.protocolo) == ("NFCe_Saida", NFCE_SP, "135260000001234")


def test_evento_montado_passa_pelo_leitor():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP, eventos=1))
    xml = montar_proc_evento(resp.eventos[0], resp.tp_amb, resp.ver_aplic)
    p = parse_xml_document(xml, empresa_cnpj=CNPJ_EMPRESA)
    assert (p.tipo_doc, p.chave, p.tp_evento, p.protocolo) == ("Evento", NFCE_SP, "110111", "135260000005678")


def test_sem_nfe_levanta_erro():
    with pytest.raises(ValueError, match="resposta sem NFe"):
        montar_nfe_proc(parse_download_response(_ret_download_assinado(NFCE_SP, com_nfe=False)), NFCE_SP)


def test_sem_nprot_ou_dhinc_levanta_erro():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP, eventos=1))
    evento = resp.eventos[0]
    with pytest.raises(ValueError, match="^resposta sem nProt$"):
        montar_nfe_proc(dataclasses.replace(resp, n_prot=""), NFCE_SP)
    with pytest.raises(ValueError, match="^resposta sem dhInc$"):
        montar_nfe_proc(dataclasses.replace(resp, dh_inc=""), NFCE_SP)
    with pytest.raises(ValueError, match="^evento sem nProt$"):
        montar_proc_evento(dataclasses.replace(evento, n_prot=""), resp.tp_amb, resp.ver_aplic)
    with pytest.raises(ValueError, match="^evento sem dhInc$"):
        montar_proc_evento(dataclasses.replace(evento, dh_inc=""), resp.tp_amb, resp.ver_aplic)


def test_evento_sem_infevento_levanta_erro():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP, eventos=1))
    evento = resp.eventos[0]
    sem_inf = dataclasses.replace(evento, evento_xml=f'<evento xmlns="{NS}" versao="1.00"/>'.encode())
    with pytest.raises(ValueError, match="^evento sem infEvento$"):
        montar_proc_evento(sem_inf, resp.tp_amb, resp.ver_aplic)
    # campos copiados do infEvento que não podem vir vazios
    for campo in ("chNFe", "tpEvento"):
        xml = re.sub(rf"<{campo}>[^<]*</{campo}>".encode(), f"<{campo}></{campo}>".encode(), evento.evento_xml)
        with pytest.raises(ValueError, match=f"^evento sem {campo}$"):
            montar_proc_evento(dataclasses.replace(evento, evento_xml=xml), resp.tp_amb, resp.ver_aplic)
