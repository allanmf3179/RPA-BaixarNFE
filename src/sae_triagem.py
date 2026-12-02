"""Triagem das chaves coladas na tela: decide o que entra na fila do SAE e por que o resto é recusado."""

from __future__ import annotations

from dataclasses import dataclass, field

from .chaves import decodificar, extrair_chaves, validar_dv
from .storage import FiscalStorage

MOTIVO_DV = "dígito verificador inválido"
MOTIVO_MODELO = "modelo diferente de 65"
MOTIVO_UF = "UF diferente de SP"
MOTIVO_EMPRESA = "empresa não cadastrada"


@dataclass
class TriagemResult:
    aceitas: dict[tuple[str, int], list[str]] = field(default_factory=dict)
    ja_baixadas: list[str] = field(default_factory=list)
    recusadas: dict[str, list[str]] = field(default_factory=dict)


def triar_chaves_sae(texto: str, empresas: list[dict], storage: FiscalStorage) -> TriagemResult:
    """Separa as chaves do texto em aceitas (por CNPJ e ambiente), já baixadas e recusadas (por motivo)."""
    ambiente_por_cnpj = {e["cnpj"]: int(e["ambiente"]) for e in empresas}
    r = TriagemResult()
    for chave in extrair_chaves(texto):
        if not validar_dv(chave):
            r.recusadas.setdefault(MOTIVO_DV, []).append(chave)
            continue
        info = decodificar(chave)
        if info.modelo != "65":
            r.recusadas.setdefault(MOTIVO_MODELO, []).append(chave)
        elif info.c_uf != "35":
            r.recusadas.setdefault(MOTIVO_UF, []).append(chave)
        elif info.cnpj not in ambiente_por_cnpj:
            r.recusadas.setdefault(MOTIVO_EMPRESA, []).append(chave)
        elif storage.has_full_xml(chave):
            r.ja_baixadas.append(chave)
        else:
            r.aceitas.setdefault((info.cnpj, ambiente_por_cnpj[info.cnpj]), []).append(chave)
    return r
