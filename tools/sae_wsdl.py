"""Baixa os WSDLs do SAE-NFC-e (SEFAZ-SP) e imprime namespace, operações e soapAction.

Usa o certificado A1 real de uma empresa cadastrada: só o usuário deve executar.
Uso: python tools/sae_wsdl.py <CNPJ> [--ambiente 1|2]
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

import requests
from lxml import etree

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from src.certificado import CertificadoError  # noqa: E402
from src.config import AMBIENTE_HOMOLOGACAO, SAE_ENDPOINTS  # noqa: E402
from src.storage import FiscalStorage  # noqa: E402

DESTINO = RAIZ / "docs" / "referencias" / "sae"
SERVICOS = {"listagem": "NFCeListagemChaves", "download": "NFCeDownloadXML"}
NS_WSDL = "http://schemas.xmlsoap.org/wsdl/"
NS_SOAP12 = "http://schemas.xmlsoap.org/wsdl/soap12/"


def _carregar_certificado(cnpj: str):
    storage = FiscalStorage()
    try:
        return storage.load_empresa_certificado(cnpj)
    except CertificadoError as exc:
        if "senha" not in str(exc).lower():
            raise
    senha = getpass.getpass(f"Senha do certificado de {cnpj}: ")
    return storage.load_empresa_certificado(cnpj, senha_override=senha)


def _resumir(conteudo: bytes) -> None:
    raiz = etree.fromstring(conteudo)
    print(f"  targetNamespace: {raiz.get('targetNamespace')}")
    for op in raiz.iter(f"{{{NS_WSDL}}}operation"):
        soap_op = op.find(f"{{{NS_SOAP12}}}operation")
        if soap_op is not None:
            print(f"  operação: {op.get('name')}  soapAction: {soap_op.get('soapAction')}")
    for el in raiz.iter("{http://www.w3.org/2001/XMLSchema}element"):
        if el.get("name"):
            print(f"  elemento: {el.get('name')}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cnpj", help="CNPJ da empresa cujo certificado será usado")
    ap.add_argument("--ambiente", type=int, choices=(1, 2), default=AMBIENTE_HOMOLOGACAO)
    args = ap.parse_args()

    cert = _carregar_certificado(args.cnpj)
    DESTINO.mkdir(parents=True, exist_ok=True)
    for chave, nome in SERVICOS.items():
        url = f"{SAE_ENDPOINTS[args.ambiente][chave]}?wsdl"
        print(f"{nome}: GET {url}")
        with cert.pem_files() as (cert_path, key_path):
            resp = requests.get(url, cert=(cert_path, key_path), timeout=35, verify=True)
        if resp.status_code != 200:
            print(f"  HTTP {resp.status_code}: {resp.text[:300]}")
            continue
        (DESTINO / f"{nome}.wsdl").write_bytes(resp.content)
        _resumir(resp.content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
