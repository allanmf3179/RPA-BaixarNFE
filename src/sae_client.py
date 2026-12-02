"""Cliente dos webservices SAE-NFC-e da SEFAZ-SP (NFCeListagemChaves e NFCeDownloadXML)."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from lxml import etree

from .certificado import CertificadoA1
from .config import (
    NS_NFE,
    NS_SOAP12,
    NS_WSDL_SAE_DOWNLOAD,
    NS_WSDL_SAE_LISTAGEM,
    SAE_ACTION_DOWNLOAD,
    SAE_ACTION_LISTAGEM,
    SAE_ENDPOINTS,
    SAE_VERSAO,
)
from .sefaz_client import SefazClientError, post_soap12


@dataclass
class ListagemResponse:
    c_stat: str
    x_motivo: str
    chaves: list[str]
    dh_emis_ult_nfce: str
    raw_xml: str


@dataclass
class SaeEvento:
    dh_inc: str
    n_prot: str
    evento_xml: bytes


@dataclass
class DownloadResponse:
    c_stat: str
    x_motivo: str
    tp_amb: str
    ver_aplic: str
    nfe_xml: bytes | None
    n_prot: str
    dh_inc: str
    eventos: list[SaeEvento] = field(default_factory=list)
    raw_xml: str = ""
    eventos_ignorados: int = 0  # grupos procEventoNFe que vieram sem o elemento evento


def _envelope(ns_wsdl: str, corpo: str) -> bytes:
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap12="{NS_SOAP12}">'
        "<soap12:Body>"
        f'<nfeDadosMsg xmlns="{ns_wsdl}">{corpo}</nfeDadosMsg>'
        "</soap12:Body>"
        "</soap12:Envelope>"
    )
    return envelope.encode("utf-8")


def build_listagem_soap(tp_amb: int, dh_inicial: str, dh_final: str | None = None) -> bytes:
    """Monta o envelope SOAP 1.2 de nfceListagemChaves (datas no formato AAAA-MM-DDThh:mm)."""
    final = f"<dataHoraFinal>{dh_final}</dataHoraFinal>" if dh_final else ""
    corpo = (
        f'<nfceListagemChaves xmlns="{NS_NFE}" versao="{SAE_VERSAO}">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<dataHoraInicial>{dh_inicial}</dataHoraInicial>"
        f"{final}"
        "</nfceListagemChaves>"
    )
    return _envelope(NS_WSDL_SAE_LISTAGEM, corpo)


def build_download_soap(tp_amb: int, chave: str) -> bytes:
    """Monta o envelope SOAP 1.2 de nfceDownloadXML para uma chave."""
    corpo = (
        f'<nfceDownloadXML xmlns="{NS_NFE}" versao="{SAE_VERSAO}">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<chNFCe>{chave}</chNFCe>"
        "</nfceDownloadXML>"
    )
    return _envelope(NS_WSDL_SAE_DOWNLOAD, corpo)


def _carregar(xml: bytes | str, elemento: str) -> tuple[etree._Element, str]:
    """Lê o XML e devolve o elemento de resposta e o texto bruto; levanta SefazClientError se não houver."""
    raw_bytes = xml.encode("utf-8") if isinstance(xml, str) else xml
    raw_txt = raw_bytes.decode("utf-8", errors="replace")
    try:
        root = etree.fromstring(raw_bytes)
    except etree.XMLSyntaxError as exc:
        raise SefazClientError(f"Resposta do SAE não é XML: {exc}") from exc

    fault = root.xpath("descendant-or-self::*[local-name()='Fault']")
    if fault:
        texto = " ".join(t.strip() for t in fault[0].xpath(".//text()") if t.strip())
        raise SefazClientError(f"SOAP Fault do SAE: {texto or 'sem detalhe'}")

    nos = root.xpath(f"descendant-or-self::*[local-name()='{elemento}']")
    if not nos:
        raise SefazClientError(
            f"Resposta do SAE sem o elemento {elemento}: {raw_txt[:300].strip()}"
        )
    return nos[0], raw_txt


def _texto(no: etree._Element | None, nome: str) -> str:
    if no is None:
        return ""
    achados = no.xpath(f"./*[local-name()='{nome}']")
    return (achados[0].text or "").strip() if achados else ""


def _filho(no: etree._Element | None, nome: str) -> etree._Element | None:
    if no is None:
        return None
    achados = no.xpath(f"./*[local-name()='{nome}']")
    return achados[0] if achados else None


def _serializar(no: etree._Element) -> bytes:
    """Serializa o elemento isolado do envelope, sem os namespaces do SOAP.

    Sem a cópia e a limpeza, o lxml leva para o elemento os xmlns do envelope
    e a assinatura do emitente (canonicalização inclusiva) deixa de conferir.
    """
    copia = copy.deepcopy(no)
    etree.cleanup_namespaces(copia)
    return etree.tostring(copia, encoding="utf-8")


def parse_listagem_response(xml: bytes | str) -> ListagemResponse:
    ret, raw = _carregar(xml, "retNfceListagemChaves")
    chaves = [
        (c.text or "").strip()
        for c in ret.xpath("./*[local-name()='chNFCe']")
        if (c.text or "").strip()
    ]
    return ListagemResponse(
        c_stat=_texto(ret, "cStat"),
        x_motivo=_texto(ret, "xMotivo"),
        chaves=chaves,
        dh_emis_ult_nfce=_texto(ret, "dhEmisUltNfce"),
        raw_xml=raw,
    )


def parse_download_response(xml: bytes | str) -> DownloadResponse:
    ret, raw = _carregar(xml, "retNfceDownloadXML")
    proc = _filho(ret, "proc")
    nfe_proc = _filho(proc, "nfeProc")
    nfe = _filho(nfe_proc, "NFe")

    eventos: list[SaeEvento] = []
    eventos_ignorados = 0
    if proc is not None:
        for pe in proc.xpath("./*[local-name()='procEventoNFe']"):
            evento = _filho(pe, "evento")
            if evento is None:
                eventos_ignorados += 1
                continue
            eventos.append(
                SaeEvento(
                    dh_inc=_texto(pe, "dhInc"),
                    n_prot=_texto(pe, "nProt"),
                    evento_xml=_serializar(evento),
                )
            )

    return DownloadResponse(
        c_stat=_texto(ret, "cStat"),
        x_motivo=_texto(ret, "xMotivo"),
        tp_amb=_texto(ret, "tpAmb"),
        ver_aplic=_texto(ret, "verAplic"),
        nfe_xml=_serializar(nfe) if nfe is not None else None,
        n_prot=_texto(nfe_proc, "nProt"),
        dh_inc=_texto(nfe_proc, "dhInc"),
        eventos=eventos,
        raw_xml=raw,
        eventos_ignorados=eventos_ignorados,
    )


class SaeClient:
    """Chama os dois serviços do SAE-NFC-e por mTLS com o certificado A1 do contribuinte."""

    def __init__(self, certificado: CertificadoA1, timeout: int = 35) -> None:
        self.certificado = certificado
        self.timeout = timeout

    def listar_chaves(self, ambiente: int, dh_inicial: str, dh_final: str | None = None) -> ListagemResponse:
        payload = build_listagem_soap(ambiente, dh_inicial, dh_final)
        url = SAE_ENDPOINTS[ambiente]["listagem"]
        raw = post_soap12(self.certificado, url, SAE_ACTION_LISTAGEM, payload, self.timeout)
        return parse_listagem_response(raw)

    def baixar_xml(self, ambiente: int, chave: str) -> DownloadResponse:
        payload = build_download_soap(ambiente, chave)
        url = SAE_ENDPOINTS[ambiente]["download"]
        raw = post_soap12(self.certificado, url, SAE_ACTION_DOWNLOAD, payload, self.timeout)
        return parse_download_response(raw)
