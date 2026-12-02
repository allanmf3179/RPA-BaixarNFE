"""Organizador local de XMLs e conciliador com planilhas fiscais (Entradas/Saídas)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

from .chaves import extrair_chaves
from .storage import FiscalStorage
from .xml_processor import parse_xml_document, save_xml_organized


@dataclass
class OrganizeResult:
    """Resultado da organização e conciliação de XMLs locais."""

    total_xmls: int = 0
    classificados: dict[str, int] = field(default_factory=dict)
    erros: list[str] = field(default_factory=list)
    numeros_entradas_xml: set[str] = field(default_factory=set)
    numeros_saidas_xml: set[str] = field(default_factory=set)
    faltantes_entradas: list[str] = field(default_factory=list)
    faltantes_saidas: list[str] = field(default_factory=list)
    chaves_entradas_planilha: int = 0
    chaves_saidas_planilha: int = 0


def extrair_chaves_e_numeros_planilha(path: str | Path) -> tuple[set[str], set[str]]:
    """Extrai chaves de 44 dígitos e números de NF de planilhas .xls/.xlsx/.csv/.txt."""
    p = Path(path)
    if not p.is_file():
        return set(), set()

    chaves: set[str] = set()
    numeros: set[str] = set()

    ext = p.suffix.lower()
    if ext in (".txt", ".csv"):
        text = p.read_text(encoding="utf-8", errors="ignore")
        chaves.update(extrair_chaves(text))
        if ext == ".csv":
            try:
                df = pd.read_csv(p, dtype=str, sep=None, engine="python")
                _scan_df(df, chaves, numeros)
            except Exception:
                pass
        return chaves, numeros

    try:
        df = pd.read_excel(p, header=None, dtype=str)
        _scan_df(df, chaves, numeros)
    except Exception:
        pass
    return chaves, numeros


def _scan_df(df: pd.DataFrame, chaves: set[str], numeros: set[str]) -> None:
    """Varre células do DataFrame buscando chaves (44 dígitos) e números de NF (padrão SEFAZ-SP P1/P2 ou coluna Número)."""
    # Detecta padrão Livro Registro SEFAZ-SP (col 0 == 'NF', col 1 == número com zeros à esquerda)
    for _, row in df.iterrows():
        vals = [str(v).strip() if pd.notna(v) else "" for v in row.tolist()]
        for v in vals:
            for ch in re.findall(r"\b\d{44}\b", v):
                chaves.add(ch)
        if len(vals) >= 2 and vals[0].upper() in ("NF", "NFE", "NF-E", "CTE", "CT-E"):
            num_digits = re.sub(r"\D", "", vals[1])
            if num_digits:
                numeros.add(str(int(num_digits)))


def organizar_pasta_xml(
    source_dir: str | Path,
    output_dir: str | Path,
    empresa_cnpj: str,
    storage: Optional[FiscalStorage] = None,
    ambiente: int = 1,
    planilha_entradas: Optional[str | Path] = None,
    planilha_saidas: Optional[str | Path] = None,
    estrutura_pastas: str = "tipo_mes",
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> OrganizeResult:
    """Lê todos os XMLs de uma pasta, classifica em Entrada/Saída/CT-e/Eventos e concilia."""
    src = Path(source_dir)
    if not src.is_dir():
        raise FileNotFoundError(f"Pasta de origem não encontrada: {src}")

    xml_files = sorted(
        p for p in src.rglob("*") if p.is_file() and p.suffix.lower() == ".xml"
    )
    result = OrganizeResult(total_xmls=len(xml_files))

    for idx, xml_path in enumerate(xml_files, start=1):
        try:
            raw = xml_path.read_bytes()
            parsed = parse_xml_document(raw, empresa_cnpj=empresa_cnpj)
            saved_path = save_xml_organized(
                raw, parsed, output_dir, empresa_cnpj, estrutura_pastas=estrutura_pastas
            )
            result.classificados[parsed.categoria] = result.classificados.get(parsed.categoria, 0) + 1

            if parsed.categoria == "NFe_Entrada" and parsed.numero:
                result.numeros_entradas_xml.add(str(int(re.sub(r"\D", "", parsed.numero) or "0")))
            elif parsed.categoria == "NFe_Saida" and parsed.numero:
                result.numeros_saidas_xml.add(str(int(re.sub(r"\D", "", parsed.numero) or "0")))

            if storage is not None and parsed.tipo_doc != "Outro":
                storage.upsert_documento(
                    parsed=parsed,
                    arquivo_path=saved_path,
                    empresa_cnpj=empresa_cnpj,
                    ambiente=ambiente,
                    xml_bytes=raw,
                )
        except Exception as exc:
            result.erros.append(f"{xml_path.name}: {exc}")

        if progress_cb and (idx % 25 == 0 or idx == len(xml_files)):
            progress_cb(idx, len(xml_files), xml_path.name)

    if planilha_entradas:
        ch_ent, num_ent = extrair_chaves_e_numeros_planilha(planilha_entradas)
        result.chaves_entradas_planilha = len(num_ent) or len(ch_ent)
        if num_ent:
            result.faltantes_entradas = sorted(num_ent - result.numeros_entradas_xml, key=lambda x: int(x))

    if planilha_saidas:
        ch_sai, num_sai = extrair_chaves_e_numeros_planilha(planilha_saidas)
        result.chaves_saidas_planilha = len(num_sai) or len(ch_sai)
        if num_sai:
            result.faltantes_saidas = sorted(num_sai - result.numeros_saidas_xml, key=lambda x: int(x))

    return result
