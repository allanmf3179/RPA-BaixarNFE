"""Raspagem assistida nos portais SEFAZ-SP e Portal Nacional com Certificado A1 (CAPTCHA manual)."""

from __future__ import annotations

import io
import queue
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .certificado import CertificadoA1
from .storage import FiscalStorage
from .xml_processor import ParsedFiscalXML, parse_xml_document, save_xml_organized


PORTAL_ORIGINS = (
    "https://nfe.fazenda.sp.gov.br",
    "https://www.nfe.fazenda.sp.gov.br",
    "https://www1.nfe.fazenda.sp.gov.br",
    "https://portal.fazenda.sp.gov.br",
    "https://www.fazenda.sp.gov.br",
    "https://nfe.fazenda.gov.br",
    "https://www.nfe.fazenda.gov.br",
    "https://www1.nfe.fazenda.gov.br",
    "https://servicos.receita.fazenda.gov.br",
)

KEY_INPUT_SELECTORS = (
    "input[id*='tbxIdNFe']",
    "input[id*='IdNFe']",
    "input[name*='IdNFe']",
    "input[id*='txtChaveAcesso']",
    "input[id*='ChaveAcesso']",
    "input[id*='Chave']",
    "input[id*='chave']",
    "input[name*='Chave']",
    "input[maxlength='44']",
)


def build_client_certificates_for_playwright(cert: CertificadoA1) -> list[dict]:
    """Monta lista de client_certificates (PEM em memória) para os portais da SEFAZ."""
    cert_pem = cert.cert_pem_bytes()
    key_pem = cert.key_pem_bytes()
    return [{"origin": origin, "cert": cert_pem, "key": key_pem} for origin in PORTAL_ORIGINS]


def processar_arquivo_baixado_portal(
    file_bytes: bytes,
    filename: str,
    storage: FiscalStorage,
    output_dir: str | Path,
    empresa_cnpj: str,
    ambiente: int = 1,
    estrutura_pastas: str = "tipo_mes",
) -> list[ParsedFiscalXML]:
    """Processa um arquivo .xml ou .zip baixado no navegador, separa por pasta e salva no SQLite."""
    items: list[bytes] = []
    if filename.lower().endswith(".zip") or file_bytes[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
            for name in zf.namelist():
                if name.lower().endswith(".xml") and not name.endswith("/"):
                    items.append(zf.read(name))
    else:
        items.append(file_bytes)

    parsed_list: list[ParsedFiscalXML] = []
    for xml_bytes in items:
        parsed = parse_xml_document(xml_bytes, empresa_cnpj=empresa_cnpj, schema="portal_web")
        if parsed.tipo_doc == "Outro":
            continue
        saved_path = save_xml_organized(
            xml_bytes,
            parsed,
            output_dir,
            empresa_cnpj,
            estrutura_pastas=estrutura_pastas,
        )
        storage.upsert_documento(
            parsed=parsed,
            arquivo_path=saved_path,
            empresa_cnpj=empresa_cnpj,
            ambiente=ambiente,
            xml_bytes=xml_bytes,
        )
        parsed_list.append(parsed)
    return parsed_list


def ingest_portal_directory(
    download_dir: str | Path,
    processed_paths: set[str],
    storage: FiscalStorage,
    output_dir: str | Path,
    empresa_cnpj: str,
    ambiente: int = 1,
    estrutura_pastas: str = "tipo_mes",
) -> list[tuple[Path, ParsedFiscalXML]]:
    """Varre arquivos .xml/.zip concluídos no diretório temporário de download do navegador."""
    results: list[tuple[Path, ParsedFiscalXML]] = []
    base = Path(download_dir)
    if not base.exists():
        return results

    for item in sorted(base.iterdir()):
        if not item.is_file():
            continue
        low = item.name.lower()
        if low.endswith((".crdownload", ".tmp", ".part")):
            continue
        resolved = str(item.resolve())
        if resolved in processed_paths:
            continue
        raw = item.read_bytes()
        if not raw:
            continue
        if not (low.endswith((".xml", ".zip")) or raw[:2] == b"PK" or b"<nfeProc" in raw[:600] or b"<NFe" in raw[:600] or b"<cteProc" in raw[:600]):
            continue
        processed_paths.add(resolved)
        parsed_list = processar_arquivo_baixado_portal(
            file_bytes=raw,
            filename=item.name,
            storage=storage,
            output_dir=output_dir,
            empresa_cnpj=empresa_cnpj,
            ambiente=ambiente,
            estrutura_pastas=estrutura_pastas,
        )
        for parsed in parsed_list:
            results.append((item, parsed))
    return results


class PortalAssistidoWorker(QThread):
    """Abre Chromium visível com Certificado A1 (sem instalar no Windows) e captura XMLs/.zip baixados.

    Não resolve nem interage com CAPTCHA — o usuário preenche o CAPTCHA manualmente no navegador.
    """

    log_msg = Signal(str, str)
    doc_captured = Signal(dict)
    download_completed = Signal()
    browser_closed = Signal()

    def __init__(
        self,
        certificado: CertificadoA1,
        storage: FiscalStorage,
        output_dir: str | Path,
        start_url: str,
        ambiente: int = 1,
        estrutura_pastas: str = "tipo_mes",
    ) -> None:
        super().__init__()
        self.certificado = certificado
        self.storage = storage
        self.output_dir = Path(output_dir)
        self.start_url = start_url
        self.ambiente = ambiente
        self.estrutura_pastas = estrutura_pastas
        self._cmd_queue: queue.Queue[tuple[str, Optional[str]]] = queue.Queue()
        self._stop_requested = False

    def request_fill_key(self, chave: str) -> None:
        self._cmd_queue.put(("fill_key", chave))

    def request_navigate(self, url: str) -> None:
        self._cmd_queue.put(("navigate", url))

    def request_capture_page(self) -> None:
        self._cmd_queue.put(("capture_page", None))

    def request_close(self) -> None:
        self._stop_requested = True
        self._cmd_queue.put(("close", None))

    def run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            self.log_msg.emit("ERR", f"[Portal Assistido] Playwright indisponível: {exc}")
            self.browser_closed.emit()
            return

        cnpj = self.certificado.documento
        client_certs = build_client_certificates_for_playwright(self.certificado)

        with tempfile.TemporaryDirectory(prefix="rpa_portal_dl_") as tmp_dl:
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(
                        headless=False,
                        downloads_path=tmp_dl,
                        args=[
                            "--disable-http2",
                            "--disable-popup-blocking",
                        ],
                    )
                    context = browser.new_context(
                        accept_downloads=True,
                        client_certificates=client_certs,
                        ignore_https_errors=True,
                        locale="pt-BR",
                    )

                    active_pages: list = []
                    processed_paths: set[str] = set()

                    def _emit_captured(parsed: ParsedFiscalXML, via: str) -> None:
                        self.log_msg.emit(
                            "OK",
                            f"[Portal/{via}] Capturado {parsed.categoria}: NF {parsed.numero} | Chave {parsed.chave}",
                        )
                        self.doc_captured.emit(
                            {
                                "chave": parsed.chave,
                                "tipo": parsed.categoria,
                                "status": f"Capturado ({via})",
                                "detalhe": f"NF {parsed.numero} salva em {parsed.categoria}",
                            }
                        )

                    def _ingest_bytes(raw: bytes, fname: str, via: str) -> bool:
                        captured = processar_arquivo_baixado_portal(
                            file_bytes=raw,
                            filename=fname,
                            storage=self.storage,
                            output_dir=self.output_dir,
                            empresa_cnpj=cnpj,
                            ambiente=self.ambiente,
                            estrutura_pastas=self.estrutura_pastas,
                        )
                        if captured:
                            for parsed in captured:
                                _emit_captured(parsed, via)
                            self.download_completed.emit()
                            return True
                        return False

                    def _attach_page_handlers(pg) -> None:
                        if pg in active_pages:
                            return
                        active_pages.append(pg)

                        def _on_download(download) -> None:
                            fname = download.suggested_filename or "portal_download.xml"
                            dest_tmp = Path(tmp_dl) / fname
                            try:
                                fail_reason = download.failure()
                                if fail_reason:
                                    self.log_msg.emit(
                                        "ERR",
                                        f"[Portal/Download] Navegador falhou ao baixar '{fname}': {fail_reason}",
                                    )
                                    return
                                download.save_as(str(dest_tmp))
                                processed_paths.add(str(dest_tmp.resolve()))
                                raw = dest_tmp.read_bytes()
                                if not _ingest_bytes(raw, fname, "Download"):
                                    preview = raw[:180].decode("utf-8", errors="ignore").strip().replace("\n", " ")
                                    self.log_msg.emit(
                                        "WARN",
                                        f"[Portal] Arquivo '{fname}' baixado não continha XML fiscal válido. Início: {preview}",
                                    )
                            except Exception as exc:
                                self.log_msg.emit("ERR", f"[Portal] Erro ao processar '{fname}': {exc}")

                        def _on_response(response) -> None:
                            try:
                                url_low = response.url.lower()
                                ctype = (response.headers.get("content-type") or "").lower()
                                cdisp = (response.headers.get("content-disposition") or "").lower()
                                if response.status >= 400:
                                    if "fazenda" in url_low or "receita" in url_low:
                                        self.log_msg.emit(
                                            "WARN",
                                            f"[Portal/HTTP {response.status}] {response.url[:110]}",
                                        )
                                    return
                                if response.status != 200:
                                    return
                                if not (
                                    "xml" in ctype
                                    or "zip" in ctype
                                    or "octet-stream" in ctype
                                    or "attachment" in cdisp
                                    or ".xml" in cdisp
                                    or ".zip" in cdisp
                                    or url_low.endswith(".xml")
                                    or "download" in url_low
                                ):
                                    return
                                body = response.body()
                                if not body:
                                    return
                                head = body[:600].lstrip()
                                if body[:2] == b"PK" or b"<nfeProc" in head or b"<NFe" in head or b"<cteProc" in head:
                                    fname = "resposta.zip" if body[:2] == b"PK" else "resposta.xml"
                                    _ingest_bytes(body, fname, "HTTP")
                            except Exception:
                                pass

                        def _on_dialog(dialog) -> None:
                            msg = (dialog.message or "").strip()
                            self.log_msg.emit("WARN", f"[Portal/Alerta] {msg}")
                            try:
                                dialog.accept()
                            except Exception:
                                pass

                        def _on_request_failed(request) -> None:
                            url_low = request.url.lower()
                            failure = request.failure or ""
                            if ("fazenda" in url_low or "receita" in url_low) and (
                                "ERR_ABORTED" not in failure or "download" in url_low or "xml" in url_low
                            ):
                                self.log_msg.emit(
                                    "WARN",
                                    f"[Portal/Rede] Falha em {request.url[:100]}: {failure}",
                                )

                        pg.on("download", _on_download)
                        pg.on("response", _on_response)
                        pg.on("popup", _attach_page_handlers)
                        pg.on("dialog", _on_dialog)
                        pg.on("requestfailed", _on_request_failed)
                        pg.on(
                            "framenavigated",
                            lambda frame: self.log_msg.emit("INFO", f"[Portal] Tela: {frame.url[:110]}")
                            if frame == pg.main_frame
                            else None,
                        )
                        pg.on("close", lambda _p=pg: active_pages.remove(_p) if _p in active_pages else None)

                    context.on("page", _attach_page_handlers)
                    page = context.new_page()
                    _attach_page_handlers(page)

                    self.log_msg.emit("INFO", f"[Portal] Abrindo {self.start_url} com certificado {cnpj}...")
                    try:
                        page.goto(self.start_url, wait_until="domcontentloaded", timeout=35000)
                    except Exception as nav_exc:
                        self.log_msg.emit("WARN", f"[Portal] Aviso ao abrir página: {nav_exc}")

                    self.log_msg.emit(
                        "INFO",
                        "[Portal] Navegador pronto! Resolva o CAPTCHA na tela do portal e clique em Download — cada XML/.zip será salvo automaticamente.",
                    )

                    while not self._stop_requested and active_pages:
                        current_page = active_pages[-1]
                        try:
                            while not self._cmd_queue.empty():
                                cmd, arg = self._cmd_queue.get_nowait()
                                if cmd == "close":
                                    self._stop_requested = True
                                    break
                                if cmd == "navigate" and arg:
                                    current_page.goto(arg, wait_until="domcontentloaded", timeout=35000)
                                elif cmd == "capture_page":
                                    try:
                                        content = current_page.content().encode("utf-8", errors="ignore")
                                        if not _ingest_bytes(content, "pagina.xml", "Página"):
                                            self.log_msg.emit(
                                                "WARN",
                                                "[Portal] A aba atual não contém o XML completo (<nfeProc>). Clique em 'Download do documento' na tela do portal.",
                                            )
                                    except Exception as cap_exc:
                                        self.log_msg.emit("ERR", f"[Portal] Erro ao capturar tela: {cap_exc}")
                                elif cmd == "fill_key" and arg:
                                    filled = self._try_fill_key(current_page, arg)
                                    if filled:
                                        self.log_msg.emit(
                                            "INFO",
                                            f"[Portal] Chave {arg} preenchida. Resolva o CAPTCHA no navegador e clique em Consultar/Download.",
                                        )
                                    else:
                                        self.log_msg.emit(
                                            "WARN",
                                            f"[Portal] Campo de chave não encontrado nesta tela — chave {arg} copiada/pronta para colar.",
                                        )
                        except queue.Empty:
                            pass
                        except Exception as loop_exc:
                            self.log_msg.emit("WARN", f"[Portal] Aviso no loop: {loop_exc}")

                        try:
                            dir_captured = ingest_portal_directory(
                                download_dir=tmp_dl,
                                processed_paths=processed_paths,
                                storage=self.storage,
                                output_dir=self.output_dir,
                                empresa_cnpj=cnpj,
                                ambiente=self.ambiente,
                                estrutura_pastas=self.estrutura_pastas,
                            )
                            if dir_captured:
                                for _path, parsed in dir_captured:
                                    _emit_captured(parsed, "Arquivo")
                                self.download_completed.emit()
                        except Exception as dir_exc:
                            self.log_msg.emit("WARN", f"[Portal] Aviso ao ler pasta temporária: {dir_exc}")

                        if self._stop_requested:
                            break
                        try:
                            current_page.wait_for_timeout(250)
                        except Exception:
                            break

                    try:
                        context.close()
                        browser.close()
                    except Exception:
                        pass
            except Exception as exc:
                self.log_msg.emit("ERR", f"[Portal] Erro ao iniciar navegador: {exc}")

        self.log_msg.emit("INFO", "[Portal] Navegador assistido encerrado.")
        self.browser_closed.emit()

    def _try_fill_key(self, page, chave: str) -> bool:
        """Preenche apenas o campo de chave de acesso na tela atual (sem tocar em CAPTCHA)."""
        for frame in [page, *page.frames]:
            for sel in KEY_INPUT_SELECTORS:
                try:
                    loc = frame.locator(sel).first
                    if loc.count() > 0 and loc.is_visible():
                        loc.fill(chave)
                        return True
                except Exception:
                    continue
        return False
