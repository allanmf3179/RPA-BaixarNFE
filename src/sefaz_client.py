"""Cliente SOAP 1.2 + mTLS + XMLDSig para WebServices SEFAZ (NF-e e CT-e)."""

from __future__ import annotations

import base64
import gzip
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import requests
from lxml import etree
from signxml import DigestAlgorithm, SignatureMethod, XMLSigner, methods, namespaces

from .certificado import CertificadoA1
from .config import (
    AMBIENTE_PRODUCAO,
    MANIFESTACAO_EVENTOS,
    NS_CTE,
    NS_NFE,
    NS_SOAP12,
    NS_WSDL_CTE_DIST,
    NS_WSDL_NFE_CONSULTA,
    NS_WSDL_NFE_DIST,
    NS_WSDL_NFE_EVENTO,
    SEFAZ_ENDPOINTS,
    get_consulta_protocolo_url,
)


class SefazClientError(Exception):
    """Erro de comunicação ou parsing na resposta da SEFAZ."""


class _SefazXMLSigner(XMLSigner):
    """Permite assinatura RSA-SHA1 exigida pelos schemas atuais de eventos da SEFAZ."""

    def check_deprecated_methods(self) -> None:
        return None


@dataclass
class DocZipItem:
    """Documento individual descompactado de um retorno DistribuicaoDFe."""

    nsu: str
    schema: str
    xml_bytes: bytes

    @property
    def xml_text(self) -> str:
        return self.xml_bytes.decode("utf-8", errors="replace")


@dataclass
class DistDFeResponse:
    """Resposta estruturada de NFeDistribuicaoDFe ou CTeDistribuicaoDFe."""

    c_stat: str
    x_motivo: str
    ult_nsu: str
    max_nsu: str
    dh_resp: str
    documentos: list[DocZipItem] = field(default_factory=list)
    raw_xml: str = ""


@dataclass
class EventoResponse:
    """Resposta estruturada de NFeRecepcaoEvento4."""

    c_stat_lote: str
    x_motivo_lote: str
    c_stat_evento: str
    x_motivo_evento: str
    n_prot: str
    ch_nfe: str
    tp_evento: str
    raw_xml: str = ""


@dataclass
class ConsultaProtocoloResponse:
    """Resposta estruturada de NFeConsultaProtocolo4."""

    c_stat: str
    x_motivo: str
    ch_nfe: str
    n_prot: str
    dh_recbto: str
    raw_xml: str = ""


def formatar_nsu(nsu: int | str) -> str:
    """Formata NSU para 15 dígitos numéricos com zeros à esquerda."""
    digits = "".join(ch for ch in str(nsu) if ch.isdigit()) or "0"
    return digits.zfill(15)[-15:]


def build_nfe_dist_soap(
    tp_amb: int,
    c_uf_autor: str,
    cnpj_ou_cpf: str,
    ult_nsu: Optional[str] = None,
    nsu: Optional[str] = None,
    ch_nfe: Optional[str] = None,
) -> bytes:
    """Monta envelope SOAP 1.2 para NFeDistribuicaoDFe."""
    doc_tag = "CNPJ" if len(cnpj_ou_cpf) == 14 else "CPF"
    if ch_nfe:
        consulta_xml = f"<consChNFe><chNFe>{ch_nfe}</chNFe></consChNFe>"
    elif nsu is not None:
        consulta_xml = f"<consNSU><NSU>{formatar_nsu(nsu)}</NSU></consNSU>"
    else:
        consulta_xml = f"<distNSU><ultNSU>{formatar_nsu(ult_nsu or 0)}</ultNSU></distNSU>"

    envelope = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap12="{NS_SOAP12}">'
        f"<soap12:Body>"
        f'<nfeDistDFeInteresse xmlns="{NS_WSDL_NFE_DIST}">'
        f"<nfeDadosMsg>"
        f'<distDFeInt xmlns="{NS_NFE}" versao="1.01">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<cUFAutor>{c_uf_autor}</cUFAutor>"
        f"<{doc_tag}>{cnpj_ou_cpf}</{doc_tag}>"
        f"{consulta_xml}"
        f"</distDFeInt>"
        f"</nfeDadosMsg>"
        f"</nfeDistDFeInteresse>"
        f"</soap12:Body>"
        f"</soap12:Envelope>"
    )
    return envelope.encode("utf-8")


def build_cte_dist_soap(
    tp_amb: int,
    c_uf_autor: str,
    cnpj_ou_cpf: str,
    ult_nsu: Optional[str] = None,
    nsu: Optional[str] = None,
    ch_cte: Optional[str] = None,
) -> bytes:
    """Monta envelope SOAP 1.2 para CTeDistribuicaoDFe."""
    doc_tag = "CNPJ" if len(cnpj_ou_cpf) == 14 else "CPF"
    if ch_cte:
        consulta_xml = f"<consChCTe><chCTe>{ch_cte}</chCTe></consChCTe>"
    elif nsu is not None:
        consulta_xml = f"<consNSU><NSU>{formatar_nsu(nsu)}</NSU></consNSU>"
    else:
        consulta_xml = f"<distNSU><ultNSU>{formatar_nsu(ult_nsu or 0)}</ultNSU></distNSU>"

    envelope = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap12="{NS_SOAP12}">'
        f"<soap12:Body>"
        f'<cteDistDFeInteresse xmlns="{NS_WSDL_CTE_DIST}">'
        f"<cteDadosMsg>"
        f'<distDFeInt xmlns="{NS_CTE}" versao="1.00">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<cUFAutor>{c_uf_autor}</cUFAutor>"
        f"<{doc_tag}>{cnpj_ou_cpf}</{doc_tag}>"
        f"{consulta_xml}"
        f"</distDFeInt>"
        f"</cteDadosMsg>"
        f"</cteDistDFeInteresse>"
        f"</soap12:Body>"
        f"</soap12:Envelope>"
    )
    return envelope.encode("utf-8")


def assinar_evento_nfe(
    evento_elem: etree._Element,
    certificado: CertificadoA1,
    reference_id: str,
) -> etree._Element:
    """Assina a tag <infEvento> com XMLDSig Enveloped RSA-SHA1 + C14N 1.0 sem prefixo ds:."""
    signer = _SefazXMLSigner(
        method=methods.enveloped,
        signature_algorithm=SignatureMethod.RSA_SHA1,
        digest_algorithm=DigestAlgorithm.SHA1,
        c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
    )
    signer.namespaces = {None: namespaces.ds}
    return signer.sign(
        evento_elem,
        key=certificado.private_key,
        cert=[certificado.certificate],
        reference_uri=f"#{reference_id}",
        always_add_key_value=False,
    )


def build_manifestacao_soap(
    certificado: CertificadoA1,
    cnpj_ou_cpf: str,
    ch_nfe: str,
    tp_evento: str = "210210",
    tp_amb: int = AMBIENTE_PRODUCAO,
    n_seq_evento: int = 1,
    id_lote: int = 1,
    justificativa: str = "",
    dh_evento: Optional[str] = None,
) -> bytes:
    """Monta e assina o lote SOAP 1.2 para Manifestação do Destinatário (NFeRecepcaoEvento4)."""
    if tp_evento not in MANIFESTACAO_EVENTOS:
        raise ValueError(f"Tipo de evento inválido para manifestação: {tp_evento}")

    desc_evento = MANIFESTACAO_EVENTOS[tp_evento]
    doc_tag = "CNPJ" if len(cnpj_ou_cpf) == 14 else "CPF"
    seq_str = str(n_seq_evento).zfill(2)
    evento_id = f"ID{tp_evento}{ch_nfe}{seq_str}"
    if dh_evento is None:
        dh_evento = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
        dh_evento = f"{dh_evento[:-2]}:{dh_evento[-2:]}"

    x_just_xml = ""
    if tp_evento == "210240":
        just_clean = (justificativa or "Operacao nao realizada pelo destinatario").strip()
        if len(just_clean) < 15:
            just_clean = just_clean.ljust(15, ".")
        x_just_xml = f"<xJust>{_escape_xml(just_clean[:255])}</xJust>"

    evento_str = (
        f'<evento xmlns="{NS_NFE}" versao="1.00">'
        f'<infEvento Id="{evento_id}">'
        f"<cOrgao>91</cOrgao>"
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<{doc_tag}>{cnpj_ou_cpf}</{doc_tag}>"
        f"<chNFe>{ch_nfe}</chNFe>"
        f"<dhEvento>{dh_evento}</dhEvento>"
        f"<tpEvento>{tp_evento}</tpEvento>"
        f"<nSeqEvento>{n_seq_evento}</nSeqEvento>"
        f"<verEvento>1.00</verEvento>"
        f'<detEvento versao="1.00">'
        f"<descEvento>{desc_evento}</descEvento>"
        f"{x_just_xml}"
        f"</detEvento>"
        f"</infEvento>"
        f"</evento>"
    )
    evento_elem = etree.fromstring(evento_str.encode("utf-8"))
    evento_assinado = assinar_evento_nfe(evento_elem, certificado, evento_id)
    evento_assinado_xml = etree.tostring(evento_assinado, encoding="unicode")

    envelope = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap12="{NS_SOAP12}">'
        f"<soap12:Body>"
        f'<nfeDadosMsg xmlns="{NS_WSDL_NFE_EVENTO}">'
        f'<envEvento xmlns="{NS_NFE}" versao="1.00">'
        f"<idLote>{id_lote}</idLote>"
        f"{evento_assinado_xml}"
        f"</envEvento>"
        f"</nfeDadosMsg>"
        f"</soap12:Body>"
        f"</soap12:Envelope>"
    )
    return envelope.encode("utf-8")


def build_consulta_protocolo_soap(ch_nfe: str, tp_amb: int = AMBIENTE_PRODUCAO) -> bytes:
    """Monta envelope SOAP 1.2 para NFeConsultaProtocolo4."""
    envelope = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:soap12="{NS_SOAP12}">'
        f"<soap12:Body>"
        f'<nfeDadosMsg xmlns="{NS_WSDL_NFE_CONSULTA}">'
        f'<consSitNFe xmlns="{NS_NFE}" versao="4.00">'
        f"<tpAmb>{tp_amb}</tpAmb>"
        f"<xServ>CONSULTAR</xServ>"
        f"<chNFe>{ch_nfe}</chNFe>"
        f"</consSitNFe>"
        f"</nfeDadosMsg>"
        f"</soap12:Body>"
        f"</soap12:Envelope>"
    )
    return envelope.encode("utf-8")


def parse_dist_response(response_xml: bytes | str) -> DistDFeResponse:
    """Faz o parsing de retDistDFeInt e descompacta todos os <docZip> (Base64 + Gzip)."""
    raw_bytes = response_xml.encode("utf-8") if isinstance(response_xml, str) else response_xml
    try:
        root = etree.fromstring(raw_bytes)
    except etree.XMLSyntaxError as exc:
        raise SefazClientError(f"XML inválido retornado pela SEFAZ: {exc}") from exc

    fault = root.xpath(".//*[local-name()='Fault']")
    if fault:
        reason = "".join(fault[0].xpath(".//*[local-name()='Text']/text()")).strip()
        raise SefazClientError(f"SOAP Fault SEFAZ: {reason or etree.tostring(fault[0], encoding='unicode')}")

    ret_nodes = root.xpath("descendant-or-self::*[local-name()='retDistDFeInt']")
    if not ret_nodes:
        raise SefazClientError("Tag <retDistDFeInt> não encontrada na resposta da SEFAZ.")

    ret = ret_nodes[0]

    def _txt(tag: str) -> str:
        val = ret.xpath(f"./*[local-name()='{tag}']/text()")
        return val[0].strip() if val else ""

    documentos: list[DocZipItem] = []
    for doc_node in ret.xpath(".//*[local-name()='docZip']"):
        nsu_attr = doc_node.get("NSU", "")
        schema_attr = doc_node.get("schema", "")
        b64_content = (doc_node.text or "").strip()
        if not b64_content:
            continue
        try:
            compressed = base64.b64decode(b64_content)
            xml_bytes = gzip.decompress(compressed)
        except Exception as exc:
            raise SefazClientError(f"Erro ao descompactar docZip NSU={nsu_attr}: {exc}") from exc
        documentos.append(DocZipItem(nsu=nsu_attr, schema=schema_attr, xml_bytes=xml_bytes))

    return DistDFeResponse(
        c_stat=_txt("cStat"),
        x_motivo=_txt("xMotivo"),
        ult_nsu=_txt("ultNSU"),
        max_nsu=_txt("maxNSU"),
        dh_resp=_txt("dhResp"),
        documentos=documentos,
        raw_xml=raw_bytes.decode("utf-8", errors="replace"),
    )


def parse_evento_response(response_xml: bytes | str) -> EventoResponse:
    """Faz o parsing de retEnvEvento retornado pelo NFeRecepcaoEvento4."""
    raw_bytes = response_xml.encode("utf-8") if isinstance(response_xml, str) else response_xml
    try:
        root = etree.fromstring(raw_bytes)
    except etree.XMLSyntaxError as exc:
        raise SefazClientError(f"XML inválido no retorno de evento: {exc}") from exc

    ret_env = root.xpath("descendant-or-self::*[local-name()='retEnvEvento']")
    if not ret_env:
        raise SefazClientError("Tag <retEnvEvento> não encontrada na resposta da SEFAZ.")
    env_node = ret_env[0]

    def _first(node: etree._Element, tag: str) -> str:
        val = node.xpath(f"./*[local-name()='{tag}']/text()")
        return val[0].strip() if val else ""

    inf_list = env_node.xpath(".//*[local-name()='retEvento']/*[local-name()='infEvento']")
    inf = inf_list[0] if inf_list else None

    return EventoResponse(
        c_stat_lote=_first(env_node, "cStat"),
        x_motivo_lote=_first(env_node, "xMotivo"),
        c_stat_evento=_first(inf, "cStat") if inf is not None else "",
        x_motivo_evento=_first(inf, "xMotivo") if inf is not None else "",
        n_prot=_first(inf, "nProt") if inf is not None else "",
        ch_nfe=_first(inf, "chNFe") if inf is not None else "",
        tp_evento=_first(inf, "tpEvento") if inf is not None else "",
        raw_xml=raw_bytes.decode("utf-8", errors="replace"),
    )


def parse_consulta_protocolo_response(response_xml: bytes | str) -> ConsultaProtocoloResponse:
    """Faz o parsing de retConsSitNFe retornado pelo NFeConsultaProtocolo4."""
    raw_bytes = response_xml.encode("utf-8") if isinstance(response_xml, str) else response_xml
    try:
        root = etree.fromstring(raw_bytes)
    except etree.XMLSyntaxError as exc:
        raise SefazClientError(f"XML inválido na consulta de protocolo: {exc}") from exc

    ret_nodes = root.xpath("descendant-or-self::*[local-name()='retConsSitNFe']")
    if not ret_nodes:
        raise SefazClientError("Tag <retConsSitNFe> não encontrada na resposta da SEFAZ.")
    ret = ret_nodes[0]

    def _first(node: etree._Element, tag: str) -> str:
        val = node.xpath(f"./*[local-name()='{tag}']/text()")
        return val[0].strip() if val else ""

    inf_prot = ret.xpath(".//*[local-name()='protNFe']/*[local-name()='infProt']")
    prot = inf_prot[0] if inf_prot else None

    return ConsultaProtocoloResponse(
        c_stat=_first(ret, "cStat"),
        x_motivo=_first(ret, "xMotivo"),
        ch_nfe=_first(ret, "chNFe") or (_first(prot, "chNFe") if prot is not None else ""),
        n_prot=_first(prot, "nProt") if prot is not None else "",
        dh_recbto=_first(prot, "dhRecbto") if prot is not None else "",
        raw_xml=raw_bytes.decode("utf-8", errors="replace"),
    )


def _escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def post_soap12(
    certificado: CertificadoA1,
    url: str,
    soap_action: str,
    payload: bytes,
    timeout: int = 35,
) -> bytes:
    """Envia um envelope SOAP 1.2 por mTLS e devolve o corpo da resposta."""
    headers = {
        "Content-Type": f'application/soap+xml; charset=utf-8; action="{soap_action}"',
        "Accept": "application/soap+xml, text/xml",
    }
    with certificado.pem_files() as (cert_path, key_path):
        try:
            resp = requests.post(
                url,
                data=payload,
                headers=headers,
                cert=(cert_path, key_path),
                timeout=timeout,
                verify=True,
            )
        except requests.RequestException as exc:
            raise SefazClientError(f"Erro de conexão HTTPS/mTLS com {url}: {exc}") from exc

    if resp.status_code >= 500 and b"Fault" not in resp.content:
        raise SefazClientError(f"HTTP {resp.status_code} em {url}: {resp.text[:400]}")
    if resp.status_code not in (200, 500):
        raise SefazClientError(f"HTTP {resp.status_code} em {url}: {resp.text[:400]}")
    return resp.content


class SefazClient:
    """Cliente de alto nível para chamadas mTLS aos WebServices da SEFAZ."""

    def __init__(self, certificado: CertificadoA1, timeout: int = 35) -> None:
        self.certificado = certificado
        self.timeout = timeout

    def _post_soap12(self, url: str, soap_action: str, payload: bytes) -> bytes:
        return post_soap12(self.certificado, url, soap_action, payload, self.timeout)

    def consultar_nfe_dist(
        self,
        cnpj_ou_cpf: str,
        c_uf_autor: str,
        ambiente: int = AMBIENTE_PRODUCAO,
        ult_nsu: Optional[str] = None,
        nsu: Optional[str] = None,
        ch_nfe: Optional[str] = None,
    ) -> DistDFeResponse:
        url = SEFAZ_ENDPOINTS[ambiente]["nfe_dist"]
        action = f"{NS_WSDL_NFE_DIST}/nfeDistDFeInteresse"
        payload = build_nfe_dist_soap(
            tp_amb=ambiente,
            c_uf_autor=c_uf_autor,
            cnpj_ou_cpf=cnpj_ou_cpf,
            ult_nsu=ult_nsu,
            nsu=nsu,
            ch_nfe=ch_nfe,
        )
        raw = self._post_soap12(url, action, payload)
        return parse_dist_response(raw)

    def consultar_cte_dist(
        self,
        cnpj_ou_cpf: str,
        c_uf_autor: str,
        ambiente: int = AMBIENTE_PRODUCAO,
        ult_nsu: Optional[str] = None,
        nsu: Optional[str] = None,
        ch_cte: Optional[str] = None,
    ) -> DistDFeResponse:
        url = SEFAZ_ENDPOINTS[ambiente]["cte_dist"]
        action = f"{NS_WSDL_CTE_DIST}/cteDistDFeInteresse"
        payload = build_cte_dist_soap(
            tp_amb=ambiente,
            c_uf_autor=c_uf_autor,
            cnpj_ou_cpf=cnpj_ou_cpf,
            ult_nsu=ult_nsu,
            nsu=nsu,
            ch_cte=ch_cte,
        )
        raw = self._post_soap12(url, action, payload)
        return parse_dist_response(raw)

    def enviar_manifestacao(
        self,
        cnpj_ou_cpf: str,
        ch_nfe: str,
        tp_evento: str = "210210",
        ambiente: int = AMBIENTE_PRODUCAO,
        n_seq_evento: int = 1,
        justificativa: str = "",
    ) -> EventoResponse:
        url = SEFAZ_ENDPOINTS[ambiente]["nfe_evento"]
        action = f"{NS_WSDL_NFE_EVENTO}/nfeRecepcaoEvento"
        payload = build_manifestacao_soap(
            certificado=self.certificado,
            cnpj_ou_cpf=cnpj_ou_cpf,
            ch_nfe=ch_nfe,
            tp_evento=tp_evento,
            tp_amb=ambiente,
            n_seq_evento=n_seq_evento,
            justificativa=justificativa,
        )
        raw = self._post_soap12(url, action, payload)
        return parse_evento_response(raw)

    def consultar_protocolo_nfe(
        self,
        ch_nfe: str,
        ambiente: int = AMBIENTE_PRODUCAO,
    ) -> ConsultaProtocoloResponse:
        uf_code = ch_nfe[:2]
        url = get_consulta_protocolo_url(uf_code, ambiente)
        action = f"{NS_WSDL_NFE_CONSULTA}/nfeConsultaNF"
        payload = build_consulta_protocolo_soap(ch_nfe=ch_nfe, tp_amb=ambiente)
        raw = self._post_soap12(url, action, payload)
        return parse_consulta_protocolo_response(raw)
