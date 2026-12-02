"""Chaves de acesso de NF-e/NFC-e (44 posições, CNPJ alfanumérico)."""
import re
from dataclasses import dataclass

RE_CHAVE = re.compile(r"(?<![0-9A-Z])[0-9]{6}[0-9A-Z]{12}[0-9]{26}(?![0-9A-Z])")


@dataclass
class ChaveInfo:
    c_uf: str
    aamm: str
    cnpj: str
    modelo: str
    serie: int
    numero: int


def extrair_chaves(texto: str) -> list[str]:
    """Chaves encontradas no texto, sem repetição, na ordem de aparição."""
    return list(dict.fromkeys(RE_CHAVE.findall(texto)))


def validar_dv(chave: str) -> bool:
    """Confere o dígito verificador (módulo 11, pesos 2 a 9) da chave."""
    if not RE_CHAVE.fullmatch(chave):
        return False
    soma = 0
    peso = 2
    for c in reversed(chave[:43]):
        soma += (ord(c) - 48) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    if dv >= 10:
        dv = 0
    return dv == int(chave[43])


def decodificar(chave: str) -> ChaveInfo:
    """Separa os campos da chave; levanta ValueError se ela for inválida."""
    if not RE_CHAVE.fullmatch(chave):
        raise ValueError(f"Chave de acesso inválida: {chave!r}")
    return ChaveInfo(
        c_uf=chave[0:2],
        aamm=chave[2:6],
        cnpj=chave[6:20],
        modelo=chave[20:22],
        serie=int(chave[22:25]),
        numero=int(chave[25:34]),
    )
