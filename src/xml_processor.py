"""Parser e classificador de XMLs fiscais (NF-e Entrada, NF-e Saída, CT-e, Eventos e Resumos)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from lxml import etree

from .chaves import RE_CHAVE
from .config import EVENTO_DESCRICOES


@dataclass
class ParsedFiscalXML:
    """Metadados normalizados extraídos de um XML fiscal."""

    doc_key: str
    chave: str
    tipo_doc: str       # NFe | CTe | Evento | Resumo | Outro
    categoria: str      # NFe_Entrada | NFe_Saida | NFCe_Saida | CTe | Eventos | Resumos | Outros
    modelo: str
    numero: str
    serie: str
    dh_emi: str
    tp_nf: str          # 0=Entrada, 1=Saída (NF-e)
    emit_cnpj: str
    emit_nome: str
    dest_cnpj: str
    dest_nome: str
    valor: float
    protocolo: str
    tp_evento: str
    n_seq_evento: str
    desc_evento: str
    schema: str
    resumo_apenas: bool


def _only_digits(val: str) -> str:
    return re.sub(r"\D", "", val or "")


def _extrair_chave(texto: str) -> str:
    """Devolve a primeira chave de acesso (aceita letras do CNPJ alfanumérico) ou só os dígitos."""
    achado = RE_CHAVE.search(texto or "")
    return achado.group(0) if achado else _only_digits(texto)


def _xp_text(node: Optional[etree._Element], expr: str) -> str:
    if node is None:
        return ""
    res = node.xpath(expr)
    if not res:
        return ""
    first = res[0]
    if isinstance(first, str):
        return first.strip()
    return (first.text or "").strip()


def _parse_float(val: str) -> float:
    try:
        return float((val or "0").replace(",", "."))
    except ValueError:
        return 0.0


def parse_xml_document(
    xml_bytes: bytes,
    empresa_cnpj: str = "",
    schema: str = "",
) -> ParsedFiscalXML:
    """Analisa um XML fiscal (NF-e, CT-e, Resumo ou Evento) e classifica sua categoria."""
    empresa_doc = _only_digits(empresa_cnpj)
    root = etree.fromstring(xml_bytes)
    local_root = etree.QName(root).localname

    # 1. Resumo NF-e (resNFe)
    if local_root == "resNFe":
        chave = _only_digits(_xp_text(root, "./*[local-name()='chNFe']"))
        emit_cnpj = _only_digits(
            _xp_text(root, "./*[local-name()='CNPJ']") or _xp_text(root, "./*[local-name()='CPF']")
        )
        emit_nome = _xp_text(root, "./*[local-name()='xNome']")
        dh_emi = _xp_text(root, "./*[local-name()='dhEmi']")
        tp_nf = _xp_text(root, "./*[local-name()='tpNF']")
        valor = _parse_float(_xp_text(root, "./*[local-name()='vNF']"))
        n_prot = _xp_text(root, "./*[local-name()='nProt']")
        modelo = chave[20:22] if len(chave) == 44 else "55"
        serie = str(int(chave[22:25])) if len(chave) == 44 else ""
        numero = str(int(chave[25:34])) if len(chave) == 44 else ""
        return ParsedFiscalXML(
            doc_key=f"RESUMO:{chave}",
            chave=chave,
            tipo_doc="Resumo",
            categoria="Resumos",
            modelo=modelo,
            numero=numero,
            serie=serie,
            dh_emi=dh_emi,
            tp_nf=tp_nf,
            emit_cnpj=emit_cnpj,
            emit_nome=emit_nome,
            dest_cnpj=empresa_doc,
            dest_nome="",
            valor=valor,
            protocolo=n_prot,
            tp_evento="",
            n_seq_evento="",
            desc_evento="Resumo NF-e (aguardando manifestação)",
            schema=schema or "resNFe",
            resumo_apenas=True,
        )

    # 2. Eventos (procEventoNFe, procEventoCTe, resEvento)
    if local_root in ("procEventoNFe", "procEventoCTe", "resEvento", "evento", "eventoCTe"):
        inf = (
            root.xpath(".//*[local-name()='evento']/*[local-name()='infEvento']")
            or root.xpath(".//*[local-name()='infEvento']")
            or [root]
        )[0]
        chave = _extrair_chave(
            _xp_text(inf, "./*[local-name()='chNFe']")
            or _xp_text(inf, "./*[local-name()='chCTe']")
            or _xp_text(root, "./*[local-name()='chNFe']")
            or _xp_text(root, "./*[local-name()='chCTe']")
        )
        tp_evento = _xp_text(inf, "./*[local-name()='tpEvento']") or _xp_text(
            root, "./*[local-name()='tpEvento']"
        )
        n_seq = (
            _xp_text(inf, "./*[local-name()='nSeqEvento']")
            or _xp_text(root, "./*[local-name()='nSeqEvento']")
            or "1"
        )
        dh_emi = _xp_text(inf, "./*[local-name()='dhEvento']") or _xp_text(
            root, "./*[local-name()='dhEvento']"
        )
        emit_cnpj = _only_digits(
            _xp_text(inf, "./*[local-name()='CNPJ']")
            or _xp_text(inf, "./*[local-name()='CPF']")
            or _xp_text(root, "./*[local-name()='CNPJ']")
        )
        desc_evento = (
            _xp_text(inf, ".//*[local-name()='descEvento']")
            or _xp_text(root, "./*[local-name()='xEvento']")
            or EVENTO_DESCRICOES.get(tp_evento, f"Evento {tp_evento}")
        )
        n_prot = _xp_text(root, ".//*[local-name()='retEvento']//*[local-name()='nProt']") or _xp_text(
            root, "./*[local-name()='nProt']"
        )
        modelo = chave[20:22] if len(chave) == 44 else ""
        numero = str(int(chave[25:34])) if len(chave) == 44 else ""
        serie = str(int(chave[22:25])) if len(chave) == 44 else ""
        return ParsedFiscalXML(
            doc_key=f"EVT:{chave}:{tp_evento}:{n_seq}",
            chave=chave,
            tipo_doc="Evento",
            categoria="Eventos",
            modelo=modelo,
            numero=numero,
            serie=serie,
            dh_emi=dh_emi,
            tp_nf="",
            emit_cnpj=emit_cnpj,
            emit_nome="",
            dest_cnpj="",
            dest_nome="",
            valor=0.0,
            protocolo=n_prot,
            tp_evento=tp_evento,
            n_seq_evento=n_seq,
            desc_evento=desc_evento,
            schema=schema or local_root,
            resumo_apenas=(local_root == "resEvento"),
        )

    # 3. CT-e / CT-e OS (cteProc, CTe, cteOSProc, CTeOS)
    inf_cte_nodes = root.xpath(".//*[local-name()='infCte']")
    if inf_cte_nodes or local_root in ("cteProc", "CTe", "cteOSProc", "CTeOS"):
        inf = inf_cte_nodes[0] if inf_cte_nodes else root
        chave = _only_digits(inf.get("Id", "")) or _only_digits(
            _xp_text(root, ".//*[local-name()='chCTe']")
        )
        ide = (inf.xpath("./*[local-name()='ide']") or [None])[0]
        emit = (inf.xpath("./*[local-name()='emit']") or [None])[0]
        dest = (inf.xpath("./*[local-name()='dest']") or [None])[0]
        rem = (inf.xpath("./*[local-name()='rem']") or [None])[0]
        vprest = (inf.xpath("./*[local-name()='vPrest']") or [None])[0]

        modelo = _xp_text(ide, "./*[local-name()='mod']") or (chave[20:22] if len(chave) == 44 else "57")
        numero = _xp_text(ide, "./*[local-name()='nCT']")
        serie = _xp_text(ide, "./*[local-name()='serie']")
        dh_emi = _xp_text(ide, "./*[local-name()='dhEmi']")
        emit_cnpj = _only_digits(
            _xp_text(emit, "./*[local-name()='CNPJ']") or _xp_text(emit, "./*[local-name()='CPF']")
        )
        emit_nome = _xp_text(emit, "./*[local-name()='xNome']")
        dest_node = dest if dest is not None else rem
        dest_cnpj = _only_digits(
            _xp_text(dest_node, "./*[local-name()='CNPJ']")
            or _xp_text(dest_node, "./*[local-name()='CPF']")
        )
        dest_nome = _xp_text(dest_node, "./*[local-name()='xNome']")
        valor = _parse_float(_xp_text(vprest, "./*[local-name()='vTPrest']"))
        n_prot = _xp_text(root, ".//*[local-name()='protCTe']//*[local-name()='nProt']")

        return ParsedFiscalXML(
            doc_key=f"CTE:{chave}",
            chave=chave,
            tipo_doc="CTe",
            categoria="CTe",
            modelo=modelo,
            numero=numero,
            serie=serie,
            dh_emi=dh_emi,
            tp_nf="",
            emit_cnpj=emit_cnpj,
            emit_nome=emit_nome,
            dest_cnpj=dest_cnpj,
            dest_nome=dest_nome,
            valor=valor,
            protocolo=n_prot,
            tp_evento="",
            n_seq_evento="",
            desc_evento="",
            schema=schema or local_root,
            resumo_apenas=False,
        )

    # 4. NF-e / NFC-e (nfeProc, NFe)
    inf_nfe_nodes = root.xpath(".//*[local-name()='infNFe']")
    if inf_nfe_nodes or local_root in ("nfeProc", "NFe"):
        inf = inf_nfe_nodes[0] if inf_nfe_nodes else root
        chave = _extrair_chave(inf.get("Id", "")) or _extrair_chave(
            _xp_text(root, ".//*[local-name()='chNFe']")
        )
        ide = (inf.xpath("./*[local-name()='ide']") or [None])[0]
        emit = (inf.xpath("./*[local-name()='emit']") or [None])[0]
        dest = (inf.xpath("./*[local-name()='dest']") or [None])[0]
        icms_tot = (inf.xpath("./*[local-name()='total']/*[local-name()='ICMSTot']") or [None])[0]

        modelo = _xp_text(ide, "./*[local-name()='mod']") or (chave[20:22] if len(chave) == 44 else "55")
        numero = _xp_text(ide, "./*[local-name()='nNF']")
        serie = _xp_text(ide, "./*[local-name()='serie']")
        dh_emi = _xp_text(ide, "./*[local-name()='dhEmi']") or _xp_text(ide, "./*[local-name()='dEmi']")
        tp_nf = _xp_text(ide, "./*[local-name()='tpNF']") or "1"

        emit_cnpj = _only_digits(
            _xp_text(emit, "./*[local-name()='CNPJ']") or _xp_text(emit, "./*[local-name()='CPF']")
        )
        emit_nome = _xp_text(emit, "./*[local-name()='xNome']")
        dest_cnpj = _only_digits(
            _xp_text(dest, "./*[local-name()='CNPJ']") or _xp_text(dest, "./*[local-name()='CPF']")
        )
        dest_nome = _xp_text(dest, "./*[local-name()='xNome']")
        valor = _parse_float(_xp_text(icms_tot, "./*[local-name()='vNF']"))
        n_prot = _xp_text(root, ".//*[local-name()='protNFe']//*[local-name()='nProt']")

        # Classificação Entrada vs Saída considerando o CNPJ da empresa
        if empresa_doc:
            if emit_cnpj == empresa_doc and tp_nf == "1":
                categoria = "NFCe_Saida" if modelo == "65" else "NFe_Saida"
            else:
                # Inclui emit != empresa (fornecedor) e notas próprias de entrada (tpNF == 0)
                categoria = "NFe_Entrada"
        else:
            if tp_nf == "1":
                categoria = "NFCe_Saida" if modelo == "65" else "NFe_Saida"
            else:
                categoria = "NFe_Entrada"

        return ParsedFiscalXML(
            doc_key=f"NFE:{chave}",
            chave=chave,
            tipo_doc="NFe",
            categoria=categoria,
            modelo=modelo,
            numero=numero,
            serie=serie,
            dh_emi=dh_emi,
            tp_nf=tp_nf,
            emit_cnpj=emit_cnpj,
            emit_nome=emit_nome,
            dest_cnpj=dest_cnpj,
            dest_nome=dest_nome,
            valor=valor,
            protocolo=n_prot,
            tp_evento="",
            n_seq_evento="",
            desc_evento="",
            schema=schema or local_root,
            resumo_apenas=False,
        )

    return ParsedFiscalXML(
        doc_key=f"OUTRO:{hash(xml_bytes)}",
        chave="",
        tipo_doc="Outro",
        categoria="Outros",
        modelo="",
        numero="",
        serie="",
        dh_emi="",
        tp_nf="",
        emit_cnpj="",
        emit_nome="",
        dest_cnpj="",
        dest_nome="",
        valor=0.0,
        protocolo="",
        tp_evento="",
        n_seq_evento="",
        desc_evento="",
        schema=schema or local_root,
        resumo_apenas=False,
    )


def save_xml_organized(
    xml_bytes: bytes,
    parsed: ParsedFiscalXML,
    output_dir: str | Path,
    empresa_cnpj: str,
    estrutura_pastas: str = "tipo_mes",
) -> Path:
    """Salva o XML separado por pasta (NFe_Entrada, NFe_Saida, NFCe_Saida, CTe, Eventos, Resumos).

    Modos de `estrutura_pastas`:
    - "tipo_mes" (padrão): <output_dir>/<CNPJ>/<Categoria>/<AAAA-MM>/<arquivo>.xml
    - "tipo_direto": <output_dir>/<CNPJ>/<Categoria>/<arquivo>.xml
    - "mes_tipo": <output_dir>/<CNPJ>/<AAAA-MM>/<Categoria>/<arquivo>.xml
    """
    base = Path(output_dir)
    emp_folder = _only_digits(empresa_cnpj) or parsed.dest_cnpj or parsed.emit_cnpj or "sem_cnpj"

    ym_match = re.match(r"(\d{4})-(\d{2})", parsed.dh_emi or "")
    ym_folder = f"{ym_match.group(1)}-{ym_match.group(2)}" if ym_match else "sem_data"

    if estrutura_pastas == "mes_tipo":
        target_dir = base / emp_folder / ym_folder / parsed.categoria
    elif estrutura_pastas == "tipo_direto":
        target_dir = base / emp_folder / parsed.categoria
    else:
        target_dir = base / emp_folder / parsed.categoria / ym_folder
    target_dir.mkdir(parents=True, exist_ok=True)

    chave_name = parsed.chave or f"doc_{abs(hash(xml_bytes))}"
    if parsed.tipo_doc == "Evento":
        seq = parsed.n_seq_evento or "1"
        filename = f"{chave_name}_{parsed.tp_evento}_{seq}_procEvento.xml"
    elif parsed.resumo_apenas:
        filename = f"{chave_name}_resumo.xml"
    else:
        filename = f"{chave_name}.xml"

    target_path = target_dir / filename
    target_path.write_bytes(xml_bytes)
    return target_path
