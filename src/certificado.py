"""Carregamento e extração de metadados de Certificado Digital A1 (.pfx/.p12) em memória."""

from __future__ import annotations

import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtensionOID, NameOID


OID_ICP_BRASIL_CPF = "2.16.76.1.3.1"
OID_ICP_BRASIL_CNPJ = "2.16.76.1.3.3"


class CertificadoError(Exception):
    """Erro ao carregar ou validar o certificado digital A1."""


@dataclass
class CertificadoA1:
    """Representa um certificado digital A1 carregado em memória (sem instalação no Windows)."""

    pfx_path: Path
    private_key: PrivateKeyTypes
    certificate: x509.Certificate
    additional_certificates: list[x509.Certificate]
    cnpj: str
    cpf: str
    titular: str
    emissor: str
    serial_number: str
    valido_de: datetime
    valido_ate: datetime
    pfx_bytes: bytes = b""

    @property
    def documento(self) -> str:
        """Retorna CNPJ (prioritário) ou CPF do certificado."""
        return self.cnpj or self.cpf

    @property
    def expirado(self) -> bool:
        """Indica se o certificado está fora da validade."""
        return datetime.now(timezone.utc) > self.valido_ate

    @property
    def dias_restantes(self) -> int:
        """Quantidade de dias até o vencimento (negativo se expirado)."""
        delta = self.valido_ate - datetime.now(timezone.utc)
        return delta.days

    def cert_pem_bytes(self) -> bytes:
        """Retorna o certificado + cadeia intermediária em PEM."""
        parts = [self.certificate.public_bytes(serialization.Encoding.PEM)]
        for ca in self.additional_certificates:
            parts.append(ca.public_bytes(serialization.Encoding.PEM))
        return b"".join(parts)

    def key_pem_bytes(self) -> bytes:
        """Retorna a chave privada em formato PEM PKCS#8 sem senha (uso temporário)."""
        return self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    @contextmanager
    def pem_files(self) -> Iterator[tuple[str, str]]:
        """Cria arquivos PEM temporários para mTLS com requests e remove ao finalizar."""
        cert_fd, cert_path = tempfile.mkstemp(prefix="sefaz_cert_", suffix=".pem")
        key_fd, key_path = tempfile.mkstemp(prefix="sefaz_key_", suffix=".pem")
        try:
            with os.fdopen(cert_fd, "wb") as f_cert:
                f_cert.write(self.cert_pem_bytes())
            with os.fdopen(key_fd, "wb") as f_key:
                f_key.write(self.key_pem_bytes())
            yield cert_path, key_path
        finally:
            for p in (cert_path, key_path):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass


def _extract_name_attr(name: x509.Name, oid: x509.ObjectIdentifier) -> str:
    attrs = name.get_attributes_for_oid(oid)
    if not attrs:
        return ""
    return str(attrs[0].value).strip()


def _extract_icp_brasil_docs(cert: x509.Certificate, cn: str) -> tuple[str, str]:
    """Extrai CNPJ (14 dígitos) e CPF (11 dígitos) via OIDs ICP-Brasil ou Common Name."""
    cnpj = ""
    cpf = ""

    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        for general_name in san:
            if isinstance(general_name, x509.OtherName):
                oid_str = general_name.type_id.dotted_string
                raw_text = general_name.value.decode("latin-1", errors="ignore")
                digits = re.sub(r"\D", "", raw_text)
                if oid_str == OID_ICP_BRASIL_CNPJ and len(digits) >= 14:
                    cnpj = digits[-14:]
                elif oid_str == OID_ICP_BRASIL_CPF and len(digits) >= 11:
                    match_cpf = re.search(r"(\d{11})", raw_text[8:] if len(raw_text) > 18 else raw_text)
                    if match_cpf:
                        cpf = match_cpf.group(1)
    except x509.ExtensionNotFound:
        pass

    if not cnpj:
        match = re.search(r":(\d{14})(?:\D|$)", cn)
        if match:
            cnpj = match.group(1)
        else:
            match_any = re.search(r"(\d{14})", cn)
            if match_any:
                cnpj = match_any.group(1)

    if not cpf and not cnpj:
        match_cpf = re.search(r":(\d{11})(?:\D|$)", cn)
        if match_cpf:
            cpf = match_cpf.group(1)

    return cnpj, cpf


def carregar_certificado_bytes(
    pfx_data: bytes,
    senha: str,
    source_name: str | Path = "sqlite.pfx",
) -> CertificadoA1:
    """Carrega um certificado A1 diretamente de bytes PKCS#12 (ex: salvo no SQLite)."""
    if not pfx_data:
        raise CertificadoError("Conteúdo do certificado .pfx/.p12 está vazio.")

    password_bytes = senha.encode("utf-8") if senha is not None else None
    try:
        private_key, certificate, additional_certs = pkcs12.load_key_and_certificates(
            pfx_data, password_bytes
        )
    except Exception as exc:
        raise CertificadoError(
            "Falha ao abrir o certificado .pfx/.p12. Verifique se a senha está correta e se o arquivo é válido."
        ) from exc

    if private_key is None or certificate is None:
        raise CertificadoError("O certificado .pfx/.p12 não contém chave privada e certificado válidos.")

    cn = _extract_name_attr(certificate.subject, NameOID.COMMON_NAME)
    org = _extract_name_attr(certificate.subject, NameOID.ORGANIZATION_NAME)
    emissor = _extract_name_attr(certificate.issuer, NameOID.COMMON_NAME) or _extract_name_attr(
        certificate.issuer, NameOID.ORGANIZATION_NAME
    )

    cnpj, cpf = _extract_icp_brasil_docs(certificate, cn)
    titular = re.sub(r":\d{11,14}$", "", cn).strip() or org or cn

    valido_de = getattr(certificate, "not_valid_before_utc", None)
    if valido_de is None:
        valido_de = certificate.not_valid_before.replace(tzinfo=timezone.utc)

    valido_ate = getattr(certificate, "not_valid_after_utc", None)
    if valido_ate is None:
        valido_ate = certificate.not_valid_after.replace(tzinfo=timezone.utc)

    return CertificadoA1(
        pfx_path=Path(source_name),
        private_key=private_key,
        certificate=certificate,
        additional_certificates=list(additional_certs or []),
        cnpj=cnpj,
        cpf=cpf,
        titular=titular,
        emissor=emissor,
        serial_number=format(certificate.serial_number, "x").upper(),
        valido_de=valido_de,
        valido_ate=valido_ate,
        pfx_bytes=pfx_data,
    )


def carregar_certificado_pfx(pfx_path: str | Path, senha: str) -> CertificadoA1:
    """Lê um arquivo .pfx/.p12 do disco e retorna CertificadoA1 com metadados extraídos."""
    path = Path(pfx_path)
    if not path.is_file():
        raise CertificadoError(f"Arquivo de certificado não encontrado: {path}")

    try:
        pfx_data = path.read_bytes()
    except OSError as exc:
        raise CertificadoError(f"Não foi possível ler o certificado: {exc}") from exc

    return carregar_certificado_bytes(pfx_data, senha, source_name=path)
