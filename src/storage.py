"""Persistência local SQLite para empresas, certificados A1 (.pfx), senhas, NSU, XMLs e catálogo."""

from __future__ import annotations

import base64
import ctypes
import gzip
import sqlite3
import sys
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

from .certificado import CertificadoA1, CertificadoError, carregar_certificado_bytes, carregar_certificado_pfx
from .config import DEFAULT_DB_PATH
from .xml_processor import ParsedFiscalXML


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def protect_secret(plain_text: str) -> str:
    """Protege uma string com Windows DPAPI (vinculada ao usuário logado) para guardar no SQLite."""
    if not plain_text:
        return ""
    if sys.platform != "win32":
        return base64.b64encode(plain_text.encode("utf-8")).decode("ascii")
    raw = plain_text.encode("utf-8")
    in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("Falha ao criptografar senha com DPAPI.")
    try:
        data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return "DPAPI:" + base64.b64encode(data).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def unprotect_secret(protected: str) -> str:
    """Descriptografa string protegida por protect_secret()."""
    if not protected:
        return ""
    if not protected.startswith("DPAPI:"):
        return base64.b64decode(protected).decode("utf-8")
    if sys.platform != "win32":
        return ""
    raw = base64.b64decode(protected[6:])
    in_blob = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("Falha ao descriptografar senha com DPAPI.")
    try:
        data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return data.decode("utf-8")
    finally:
        kernel32.LocalFree(out_blob.pbData)


class FiscalStorage:
    """Gerencia o banco SQLite local do aplicativo (empresas, PFX, XMLs e estado NSU)."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_column(self, conn: sqlite3.Connection, table: str, col: str, ddl_type: str) -> None:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_type}")

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS nsu_state (
                    cnpj TEXT NOT NULL,
                    ambiente INTEGER NOT NULL,
                    servico TEXT NOT NULL,
                    ult_nsu TEXT NOT NULL DEFAULT '000000000000000',
                    max_nsu TEXT NOT NULL DEFAULT '000000000000000',
                    cooldown_until TEXT DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (cnpj, ambiente, servico)
                );

                CREATE TABLE IF NOT EXISTS documentos (
                    doc_key TEXT PRIMARY KEY,
                    chave TEXT,
                    tipo_doc TEXT,
                    categoria TEXT,
                    modelo TEXT,
                    numero TEXT,
                    serie TEXT,
                    dh_emi TEXT,
                    tp_nf TEXT,
                    emit_cnpj TEXT,
                    emit_nome TEXT,
                    dest_cnpj TEXT,
                    dest_nome TEXT,
                    valor REAL DEFAULT 0.0,
                    nsu TEXT DEFAULT '',
                    schema TEXT DEFAULT '',
                    protocolo TEXT DEFAULT '',
                    tp_evento TEXT DEFAULT '',
                    desc_evento TEXT DEFAULT '',
                    manifestado INTEGER DEFAULT 0,
                    manifesto_evento TEXT DEFAULT '',
                    arquivo_path TEXT DEFAULT '',
                    xml_gz BLOB,
                    empresa_cnpj TEXT DEFAULT '',
                    ambiente INTEGER DEFAULT 1,
                    baixado_em TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_docs_chave ON documentos(chave);
                CREATE INDEX IF NOT EXISTS idx_docs_cat ON documentos(categoria);
                CREATE INDEX IF NOT EXISTS idx_docs_emp ON documentos(empresa_cnpj);

                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS empresas (
                    cnpj TEXT PRIMARY KEY,
                    razao_social TEXT NOT NULL,
                    apelido TEXT DEFAULT '',
                    uf TEXT NOT NULL DEFAULT 'SP',
                    ambiente INTEGER NOT NULL DEFAULT 1,
                    pfx_path TEXT NOT NULL DEFAULT '',
                    pfx_nome TEXT DEFAULT '',
                    pfx_blob BLOB,
                    senha_enc TEXT DEFAULT '',
                    valido_ate TEXT DEFAULT '',
                    serial_number TEXT DEFAULT '',
                    ativa INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sefaz_rate_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cnpj TEXT NOT NULL,
                    ambiente INTEGER NOT NULL,
                    servico TEXT NOT NULL,
                    tipo_consulta TEXT NOT NULL,
                    queried_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rate_lookup ON sefaz_rate_log(cnpj, ambiente, servico, tipo_consulta, queried_at);

                CREATE TABLE IF NOT EXISTS fila_download (
                    chave TEXT NOT NULL,
                    ambiente INTEGER NOT NULL,
                    empresa_cnpj TEXT NOT NULL,
                    modelo TEXT NOT NULL,
                    rota TEXT NOT NULL,
                    status TEXT NOT NULL,
                    origem TEXT NOT NULL,
                    tentativas INTEGER NOT NULL DEFAULT 0,
                    c_stat TEXT DEFAULT '',
                    detalhe TEXT DEFAULT '',
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL,
                    PRIMARY KEY (chave, ambiente)
                );
                CREATE INDEX IF NOT EXISTS idx_fila_status ON fila_download(rota, empresa_cnpj, status);
                """
            )
            # Migração incremental caso o banco tenha sido criado em versão anterior
            self._ensure_column(conn, "empresas", "pfx_nome", "TEXT DEFAULT ''")
            self._ensure_column(conn, "empresas", "pfx_blob", "BLOB")
            self._ensure_column(conn, "documentos", "xml_gz", "BLOB")

    # ---- Cadastro Multi-Empresas & Certificados no SQLite ----
    def upsert_empresa(
        self,
        cnpj: str,
        razao_social: str,
        pfx_path: str | Path = "",
        uf: str = "SP",
        ambiente: int = 1,
        apelido: str = "",
        valido_ate: str = "",
        serial_number: str = "",
        ativa: bool = True,
        senha: Optional[str] = None,
        salvar_senha: Optional[bool] = None,
        pfx_blob: Optional[bytes] = None,
        pfx_nome: str = "",
    ) -> None:
        """Cadastra ou atualiza empresa e armazena o binário do certificado (.pfx) no SQLite."""
        now_iso = datetime.now(timezone.utc).isoformat()
        path_str = str(pfx_path) if pfx_path else ""
        nome_arq = pfx_nome or (Path(path_str).name if path_str else "")

        if pfx_blob is None and path_str and Path(path_str).is_file():
            pfx_blob = Path(path_str).read_bytes()

        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()

            if salvar_senha is False:
                senha_enc = ""
            elif senha is not None and (salvar_senha is True or salvar_senha is None):
                senha_enc = protect_secret(senha) if senha else ""
            else:
                senha_enc = existing["senha_enc"] if existing else ""

            final_blob = pfx_blob if pfx_blob is not None else (existing["pfx_blob"] if existing else None)
            final_nome = nome_arq or (existing["pfx_nome"] if existing else "")
            created_at = existing["created_at"] if existing else now_iso

            conn.execute(
                """
                INSERT INTO empresas (
                    cnpj, razao_social, apelido, uf, ambiente, pfx_path, pfx_nome, pfx_blob,
                    senha_enc, valido_ate, serial_number, ativa, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cnpj) DO UPDATE SET
                    razao_social = excluded.razao_social,
                    apelido = excluded.apelido,
                    uf = excluded.uf,
                    ambiente = excluded.ambiente,
                    pfx_path = excluded.pfx_path,
                    pfx_nome = excluded.pfx_nome,
                    pfx_blob = excluded.pfx_blob,
                    senha_enc = excluded.senha_enc,
                    valido_ate = excluded.valido_ate,
                    serial_number = excluded.serial_number,
                    ativa = excluded.ativa,
                    updated_at = excluded.updated_at
                """,
                (
                    cnpj,
                    razao_social,
                    apelido.strip(),
                    uf.upper(),
                    int(ambiente),
                    path_str,
                    final_nome,
                    final_blob,
                    senha_enc,
                    valido_ate,
                    serial_number,
                    1 if ativa else 0,
                    created_at,
                    now_iso,
                ),
            )

    def list_empresas(self, apenas_ativas: bool = False) -> list[dict[str, Any]]:
        query = (
            "SELECT cnpj, razao_social, apelido, uf, ambiente, pfx_path, pfx_nome, "
            "length(pfx_blob) as pfx_size, senha_enc, valido_ate, serial_number, ativa, "
            "created_at, updated_at FROM empresas"
        )
        if apenas_ativas:
            query += " WHERE ativa = 1"
        query += " ORDER BY razao_social ASC, cnpj ASC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
            return [dict(r) for r in rows]

    def get_empresa(self, cnpj: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
            return dict(row) if row else None

    def get_empresa_senha(self, cnpj: str) -> Optional[str]:
        emp = self.get_empresa(cnpj)
        if not emp or not emp.get("senha_enc"):
            return None
        return unprotect_secret(str(emp["senha_enc"]))

    def load_empresa_certificado(self, cnpj: str, senha_override: Optional[str] = None) -> CertificadoA1:
        """Carrega o CertificadoA1 direto do BLOB salvo no SQLite (com fallback para pfx_path)."""
        emp = self.get_empresa(cnpj)
        if not emp:
            raise CertificadoError(f"Empresa {cnpj} não encontrada no banco SQLite.")

        senha = senha_override if senha_override is not None else self.get_empresa_senha(cnpj)
        if senha is None:
            raise CertificadoError(f"Senha do certificado de {cnpj} não está salva no banco.")

        blob = emp.get("pfx_blob")
        if blob:
            return carregar_certificado_bytes(
                bytes(blob),
                senha,
                source_name=emp.get("pfx_nome") or emp.get("pfx_path") or f"{cnpj}.pfx",
            )
        if emp.get("pfx_path"):
            return carregar_certificado_pfx(emp["pfx_path"], senha)
        raise CertificadoError(f"Nenhum certificado .pfx armazenado para a empresa {cnpj}.")

    def set_empresa_ativa(self, cnpj: str, ativa: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE empresas SET ativa = ?, updated_at = ? WHERE cnpj = ?",
                (1 if ativa else 0, datetime.now(timezone.utc).isoformat(), cnpj),
            )

    def delete_empresa(self, cnpj: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM empresas WHERE cnpj = ?", (cnpj,))

    # ---- Configurações ----
    def set_config(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_config (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_config(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_config WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    # ---- Controle de NSU e Cooldown SEFAZ ----
    def get_nsu_state(self, cnpj: str, ambiente: int, servico: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM nsu_state WHERE cnpj = ? AND ambiente = ? AND servico = ?",
                (cnpj, ambiente, servico),
            ).fetchone()
            if not row:
                return {
                    "cnpj": cnpj,
                    "ambiente": ambiente,
                    "servico": servico,
                    "ult_nsu": "000000000000000",
                    "max_nsu": "000000000000000",
                    "cooldown_until": "",
                    "updated_at": "",
                }
            return dict(row)

    def update_nsu_state(
        self,
        cnpj: str,
        ambiente: int,
        servico: str,
        ult_nsu: str,
        max_nsu: str,
        cooldown_minutes: int = 0,
    ) -> None:
        now = datetime.now(timezone.utc)
        cooldown_until = ""
        if cooldown_minutes > 0:
            cooldown_until = (now + timedelta(minutes=cooldown_minutes)).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO nsu_state (cnpj, ambiente, servico, ult_nsu, max_nsu, cooldown_until, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cnpj, ambiente, servico) DO UPDATE SET
                    ult_nsu = excluded.ult_nsu,
                    max_nsu = excluded.max_nsu,
                    cooldown_until = excluded.cooldown_until,
                    updated_at = excluded.updated_at
                """,
                (cnpj, ambiente, servico, ult_nsu, max_nsu, cooldown_until, now.isoformat()),
            )

    def clear_cooldown(self, cnpj: str, ambiente: int, servico: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE nsu_state SET cooldown_until = '' WHERE cnpj = ? AND ambiente = ? AND servico = ?",
                (cnpj, ambiente, servico),
            )

    def get_remaining_cooldown_seconds(self, cnpj: str, ambiente: int, servico: str) -> int:
        state = self.get_nsu_state(cnpj, ambiente, servico)
        cd_str = state.get("cooldown_until") or ""
        if not cd_str:
            return 0
        try:
            cd_dt = datetime.fromisoformat(cd_str)
            diff = (cd_dt - datetime.now(timezone.utc)).total_seconds()
            return max(0, int(diff))
        except ValueError:
            return 0

    def set_cooldown(self, cnpj: str, ambiente: int, servico: str, cooldown_minutes: int = 65) -> None:
        """Ativa cooldown preservando ult_nsu e max_nsu atuais."""
        st = self.get_nsu_state(cnpj, ambiente, servico)
        self.update_nsu_state(
            cnpj,
            ambiente,
            servico,
            st["ult_nsu"],
            st["max_nsu"],
            cooldown_minutes=cooldown_minutes,
        )

    def record_sefaz_query(self, cnpj: str, ambiente: int, servico: str, tipo_consulta: str) -> None:
        """Registra uma consulta SEFAZ para controle do limite de 20 consultas/hora (NT 2014.002)."""
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(hours=2)).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sefaz_rate_log (cnpj, ambiente, servico, tipo_consulta, queried_at) VALUES (?, ?, ?, ?, ?)",
                (cnpj, int(ambiente), servico, tipo_consulta, now.isoformat()),
            )
            conn.execute("DELETE FROM sefaz_rate_log WHERE queried_at < ?", (cutoff,))

    def count_recent_queries(
        self,
        cnpj: str,
        ambiente: int,
        servico: str,
        tipo_consulta: Optional[str] = "consCh",
        window_minutes: int = 60,
    ) -> tuple[int, int]:
        """Retorna (qtd_consultas_na_janela, segundos_para_liberar_mais_antiga)."""
        now = datetime.now(timezone.utc)
        window_start = (now - timedelta(minutes=window_minutes)).isoformat()
        query = (
            "SELECT queried_at FROM sefaz_rate_log "
            "WHERE cnpj = ? AND ambiente = ? AND servico = ? AND queried_at >= ?"
        )
        params: list[Any] = [cnpj, int(ambiente), servico, window_start]
        if tipo_consulta:
            query += " AND tipo_consulta = ?"
            params.append(tipo_consulta)
        query += " ORDER BY queried_at ASC"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        if not rows:
            return 0, 0
        try:
            oldest = datetime.fromisoformat(str(rows[0]["queried_at"]))
            expires_at = oldest + timedelta(minutes=window_minutes)
            rem_sec = max(0, int((expires_at - now).total_seconds()))
        except ValueError:
            rem_sec = 0
        return len(rows), rem_sec

    def has_full_xml(self, chave: str) -> bool:
        """Indica se o XML completo (NFE/CTE) já está salvo para a chave."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM documentos WHERE chave = ? AND tipo_doc IN ('NFe', 'CTe') LIMIT 1",
                (chave,),
            ).fetchone()
            return row is not None

    def list_chaves_saida_eventos(
        self,
        empresa_cnpj: str,
        competencias: Optional[set[str]] = None,
        min_nnf: int = 0,
        apenas_sem_xml: bool = True,
    ) -> list[dict[str, Any]]:
        """Extrai chaves de NF-e de emissão própria detectadas via Eventos do DistDFe."""
        aamm_set: set[str] = set()
        for comp in competencias or set():
            c = comp.strip()
            if len(c) == 7 and "-" in c:  # AAAA-MM -> AAMM
                aamm_set.add(c[2:4] + c[5:7])
            elif len(c) == 4 and c.isdigit():
                aamm_set.add(c)

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    e.chave,
                    substr(e.chave, 3, 4) AS aamm,
                    CAST(substr(e.chave, 26, 9) AS INTEGER) AS nnf,
                    MIN(e.dh_emi) AS dh_emi,
                    GROUP_CONCAT(DISTINCT e.tp_evento) AS eventos
                FROM documentos e
                WHERE e.tipo_doc = 'Evento'
                  AND length(e.chave) = 44
                  AND substr(e.chave, 7, 14) = ?
                GROUP BY e.chave
                ORDER BY nnf ASC
                """,
                (empresa_cnpj,),
            ).fetchall()

            existing_full: set[str] = set()
            if apenas_sem_xml:
                full_rows = conn.execute(
                    "SELECT chave FROM documentos WHERE tipo_doc = 'NFe' AND empresa_cnpj = ?",
                    (empresa_cnpj,),
                ).fetchall()
                existing_full = {str(r["chave"]) for r in full_rows}

        result: list[dict[str, Any]] = []
        for r in rows:
            ch = str(r["chave"])
            aamm = str(r["aamm"])
            nnf = int(r["nnf"] or 0)
            if aamm_set and aamm not in aamm_set:
                continue
            if min_nnf > 0 and nnf < min_nnf:
                continue
            if apenas_sem_xml and ch in existing_full:
                continue
            result.append(
                {
                    "chave": ch,
                    "aamm": aamm,
                    "nnf": nnf,
                    "dh_emi": str(r["dh_emi"] or ""),
                    "eventos": str(r["eventos"] or ""),
                }
            )
        return result

    # ---- Fila persistente de download ----
    def enfileirar(
        self,
        chaves: Iterable[str],
        empresa_cnpj: str,
        ambiente: int,
        modelo: str,
        rota: str,
        origem: str,
    ) -> int:
        """Insere chaves como pendentes, ignorando as que já existem. Devolve quantas entraram."""
        agora = datetime.now(timezone.utc).isoformat()
        entraram = 0
        with self._connect() as conn:
            for chave in chaves:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO fila_download "
                    "(chave, ambiente, empresa_cnpj, modelo, rota, status, origem, criado_em, atualizado_em) "
                    "VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?, ?)",
                    (chave, int(ambiente), empresa_cnpj, modelo, rota, origem, agora, agora),
                )
                entraram += cur.rowcount
        return entraram

    def proximas_pendentes(
        self, rota: str, empresa_cnpj: str, ambiente: int, limite: int = 200
    ) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chave FROM fila_download "
                "WHERE rota = ? AND empresa_cnpj = ? AND ambiente = ? AND status = 'pendente' "
                "ORDER BY criado_em ASC, chave ASC LIMIT ?",
                (rota, empresa_cnpj, int(ambiente), int(limite)),
            ).fetchall()
            return [str(r["chave"]) for r in rows]

    def marcar_fila(
        self, chave: str, ambiente: int, status: str, c_stat: str = "", detalhe: str = ""
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE fila_download SET status = ?, c_stat = ?, detalhe = ?, "
                "tentativas = tentativas + 1, atualizado_em = ? WHERE chave = ? AND ambiente = ?",
                (status, c_stat, detalhe, datetime.now(timezone.utc).isoformat(), chave, int(ambiente)),
            )

    def contar_fila(self, rota: str, empresa_cnpj: str = "") -> dict[str, int]:
        sql = "SELECT status, COUNT(*) AS n FROM fila_download WHERE rota = ?"
        params: list[Any] = [rota]
        if empresa_cnpj:
            sql += " AND empresa_cnpj = ?"
            params.append(empresa_cnpj)
        sql += " GROUP BY status"
        totais = {"pendente": 0, "baixado": 0, "fora_prazo": 0, "erro": 0}
        with self._connect() as conn:
            for r in conn.execute(sql, params).fetchall():
                totais[str(r["status"])] = int(r["n"])
        return totais

    def listar_fila(
        self, rota: str, empresa_cnpj: str = "", status: str = "", limite: int = 2000
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fila_download WHERE rota = ?"
        params: list[Any] = [rota]
        if empresa_cnpj:
            sql += " AND empresa_cnpj = ?"
            params.append(empresa_cnpj)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY atualizado_em DESC, criado_em DESC, chave DESC LIMIT ?"
        params.append(int(limite))
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def reabrir_erros(self, rota: str, empresa_cnpj: str = "") -> int:
        sql = "UPDATE fila_download SET status = 'pendente', atualizado_em = ? WHERE rota = ? AND status = 'erro'"
        params: list[Any] = [datetime.now(timezone.utc).isoformat(), rota]
        if empresa_cnpj:
            sql += " AND empresa_cnpj = ?"
            params.append(empresa_cnpj)
        with self._connect() as conn:
            return conn.execute(sql, params).rowcount

    # ---- Catálogo de Documentos + XML em SQLite ----
    def upsert_documento(
        self,
        parsed: ParsedFiscalXML,
        arquivo_path: str | Path,
        empresa_cnpj: str,
        ambiente: int,
        nsu: str = "",
        manifestado: Optional[bool] = None,
        manifesto_evento: str = "",
        xml_bytes: Optional[bytes] = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        if xml_bytes is None and arquivo_path and Path(arquivo_path).is_file():
            xml_bytes = Path(arquivo_path).read_bytes()
        xml_gz = gzip.compress(xml_bytes) if xml_bytes else None

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT manifestado, manifesto_evento, xml_gz FROM documentos WHERE doc_key = ?",
                (parsed.doc_key,),
            ).fetchone()
            man_int = (
                1 if manifestado else (0 if manifestado is False else (existing["manifestado"] if existing else 0))
            )
            man_evt = manifesto_evento or (existing["manifesto_evento"] if existing else "")
            final_gz = xml_gz if xml_gz is not None else (existing["xml_gz"] if existing else None)

            conn.execute(
                """
                INSERT INTO documentos (
                    doc_key, chave, tipo_doc, categoria, modelo, numero, serie, dh_emi, tp_nf,
                    emit_cnpj, emit_nome, dest_cnpj, dest_nome, valor, nsu, schema, protocolo,
                    tp_evento, desc_evento, manifestado, manifesto_evento, arquivo_path, xml_gz,
                    empresa_cnpj, ambiente, baixado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_key) DO UPDATE SET
                    valor = CASE WHEN excluded.valor > 0 THEN excluded.valor ELSE documentos.valor END,
                    nsu = CASE WHEN excluded.nsu != '' THEN excluded.nsu ELSE documentos.nsu END,
                    protocolo = CASE WHEN excluded.protocolo != '' THEN excluded.protocolo ELSE documentos.protocolo END,
                    manifestado = excluded.manifestado,
                    manifesto_evento = excluded.manifesto_evento,
                    arquivo_path = excluded.arquivo_path,
                    xml_gz = COALESCE(excluded.xml_gz, documentos.xml_gz),
                    baixado_em = excluded.baixado_em
                """,
                (
                    parsed.doc_key,
                    parsed.chave,
                    parsed.tipo_doc,
                    parsed.categoria,
                    parsed.modelo,
                    parsed.numero,
                    parsed.serie,
                    parsed.dh_emi,
                    parsed.tp_nf,
                    parsed.emit_cnpj,
                    parsed.emit_nome,
                    parsed.dest_cnpj,
                    parsed.dest_nome,
                    parsed.valor,
                    nsu,
                    parsed.schema,
                    parsed.protocolo,
                    parsed.tp_evento,
                    parsed.desc_evento,
                    man_int,
                    man_evt,
                    str(arquivo_path),
                    final_gz,
                    empresa_cnpj,
                    ambiente,
                    now_iso,
                ),
            )

    def get_documento_xml_bytes(self, doc_key: str) -> Optional[bytes]:
        """Recupera os bytes do XML diretamente do SQLite (xml_gz) ou do arquivo em disco."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT xml_gz, arquivo_path FROM documentos WHERE doc_key = ?", (doc_key,)
            ).fetchone()
            if not row:
                return None
            if row["xml_gz"]:
                return gzip.decompress(bytes(row["xml_gz"]))
            path = row["arquivo_path"]
            if path and Path(path).is_file():
                return Path(path).read_bytes()
            return None

    def mark_manifestado(self, chave: str, tp_evento: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE documentos SET manifestado = 1, manifesto_evento = ? WHERE chave = ?",
                (tp_evento, chave),
            )

    def list_documentos(
        self,
        empresa_cnpj: str = "",
        categoria: str = "",
        texto: str = "",
        competencia: str = "",
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT doc_key, chave, tipo_doc, categoria, modelo, numero, serie, dh_emi, tp_nf, "
            "emit_cnpj, emit_nome, dest_cnpj, dest_nome, valor, nsu, schema, protocolo, "
            "tp_evento, desc_evento, manifestado, manifesto_evento, arquivo_path, "
            "CASE WHEN xml_gz IS NOT NULL THEN 1 ELSE 0 END as tem_xml_db, "
            "empresa_cnpj, ambiente, baixado_em FROM documentos WHERE 1=1"
        )
        params: list[Any] = []
        if empresa_cnpj:
            query += " AND empresa_cnpj = ?"
            params.append(empresa_cnpj)
        if categoria and categoria != "Todos":
            query += " AND categoria = ?"
            params.append(categoria)
        if competencia and competencia != "Todas":
            query += " AND dh_emi LIKE ?"
            params.append(f"{competencia.strip()}%")
        if texto:
            like = f"%{texto.strip()}%"
            query += (
                " AND (chave LIKE ? OR numero LIKE ? OR emit_cnpj LIKE ? OR emit_nome LIKE ? "
                "OR dest_cnpj LIKE ? OR dest_nome LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])
        query += " ORDER BY dh_emi DESC, baixado_em DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def list_competencias(self, empresa_cnpj: str = "") -> list[str]:
        """Lista os meses (AAAA-MM) existentes no catálogo."""
        where = "WHERE empresa_cnpj = ? AND length(dh_emi) >= 7" if empresa_cnpj else "WHERE length(dh_emi) >= 7"
        params = [empresa_cnpj] if empresa_cnpj else []
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT substr(dh_emi, 1, 7) as comp FROM documentos {where} ORDER BY comp DESC",
                params,
            ).fetchall()
            return [str(r["comp"]) for r in rows if r["comp"]]

    def get_stats(self, empresa_cnpj: str = "") -> dict[str, Any]:
        where = "WHERE empresa_cnpj = ?" if empresa_cnpj else ""
        params = [empresa_cnpj] if empresa_cnpj else []
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT categoria, COUNT(*) as qtd, COALESCE(SUM(valor), 0) as total "
                f"FROM documentos {where} GROUP BY categoria",
                params,
            ).fetchall()
            return {
                r["categoria"]: {"qtd": r["qtd"], "total": float(r["total"] or 0.0)}
                for r in rows
            }

    def export_to_excel(self, docs: list[dict[str, Any]], output_xlsx: str | Path) -> Path:
        out_path = Path(output_xlsx)
        df = pd.DataFrame(docs)
        if not df.empty:
            cols = [
                "empresa_cnpj", "categoria", "tipo_doc", "modelo", "numero", "serie", "dh_emi",
                "emit_cnpj", "emit_nome", "dest_cnpj", "dest_nome", "valor",
                "chave", "protocolo", "nsu", "manifestado", "manifesto_evento", "arquivo_path",
            ]
            existing_cols = [c for c in cols if c in df.columns]
            df = df[existing_cols]
        df.to_excel(out_path, index=False)
        return out_path
