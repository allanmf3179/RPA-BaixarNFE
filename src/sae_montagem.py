"""Reconstrói nfeProc e procEventoNFe a partir da resposta do SAE-NFC-e.

O SAE devolve a NFe assinada e, soltos, dhInc e nProt. Aqui eles viram o
protNFe / retEvento que os sistemas contábeis esperam, sem tocar na NFe do emitente.
"""

from __future__ import annotations

from lxml import etree

from .config import NS_NFE
from .sae_client import DownloadResponse, SaeEvento


def _q(nome: str) -> str:
    return f"{{{NS_NFE}}}{nome}"


def _sub(pai: etree._Element, nome: str, texto: str) -> etree._Element:
    no = etree.SubElement(pai, _q(nome))
    no.text = texto
    return no


def montar_nfe_proc(resp: DownloadResponse, chave: str) -> bytes:
    """Monta o nfeProc (NFe + protNFe). A NFe é inserida como foi lida, sem remontar."""
    if resp.nfe_xml is None:
        raise ValueError("resposta sem NFe")
    if not resp.n_prot:
        raise ValueError("resposta sem nProt")
    if not resp.dh_inc:
        raise ValueError("resposta sem dhInc")
    nfe = etree.fromstring(resp.nfe_xml)

    proc = etree.Element(_q("nfeProc"), versao="4.00", nsmap={None: NS_NFE})
    proc.append(nfe)
    prot = etree.SubElement(proc, _q("protNFe"), versao="4.00")
    inf = etree.SubElement(prot, _q("infProt"))
    _sub(inf, "tpAmb", resp.tp_amb)
    _sub(inf, "verAplic", resp.ver_aplic)
    _sub(inf, "chNFe", chave)
    _sub(inf, "dhRecbto", resp.dh_inc)
    _sub(inf, "nProt", resp.n_prot)
    digest = nfe.xpath(
        "./*[local-name()='Signature']//*[local-name()='DigestValue']"
    )
    if digest:
        _sub(inf, "digVal", (digest[0].text or "").strip())
    _sub(inf, "cStat", "100")
    _sub(inf, "xMotivo", "Autorizado o uso da NF-e")
    return etree.tostring(proc, encoding="utf-8", xml_declaration=True)


def montar_proc_evento(evento: SaeEvento, tp_amb: str, ver_aplic: str) -> bytes:
    """Monta o procEventoNFe (evento + retEvento) com o evento como foi lido."""
    if not evento.n_prot:
        raise ValueError("evento sem nProt")
    if not evento.dh_inc:
        raise ValueError("evento sem dhInc")
    ev = etree.fromstring(evento.evento_xml)
    versao = ev.get("versao", "1.00")
    achados_inf = ev.xpath("./*[local-name()='infEvento']")
    if not achados_inf:
        raise ValueError("evento sem infEvento")
    inf_ev = achados_inf[0]

    def copiado(nome: str) -> str:
        achados = inf_ev.xpath(f"./*[local-name()='{nome}']")
        return (achados[0].text or "").strip() if achados else ""

    ch_nfe = copiado("chNFe")
    if not ch_nfe:
        raise ValueError("evento sem chNFe")
    tp_evento = copiado("tpEvento")
    if not tp_evento:
        raise ValueError("evento sem tpEvento")

    proc = etree.Element(_q("procEventoNFe"), versao=versao, nsmap={None: NS_NFE})
    proc.append(ev)
    ret = etree.SubElement(proc, _q("retEvento"), versao=versao)
    inf = etree.SubElement(ret, _q("infEvento"))
    _sub(inf, "tpAmb", tp_amb)
    _sub(inf, "verAplic", ver_aplic)
    _sub(inf, "cOrgao", copiado("cOrgao"))
    _sub(inf, "cStat", "135")
    _sub(inf, "xMotivo", "Evento registrado e vinculado a NF-e")
    _sub(inf, "chNFe", ch_nfe)
    _sub(inf, "tpEvento", tp_evento)
    _sub(inf, "nSeqEvento", copiado("nSeqEvento"))
    _sub(inf, "dhRegEvento", evento.dh_inc)
    _sub(inf, "nProt", evento.n_prot)
    return etree.tostring(proc, encoding="utf-8", xml_declaration=True)
