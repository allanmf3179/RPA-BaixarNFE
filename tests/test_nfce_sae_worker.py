from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src import nfce_sae_worker
from src.nfce_sae_worker import TZ_BRASILIA, NfceSaeWorker, calcular_inicio
from src.sae_client import DownloadResponse, ListagemResponse, parse_download_response
from src.sefaz_client import SefazClientError
from src.storage import FiscalStorage
from src.workers import EmpresaTarget
from src.xml_processor import parse_xml_document
from tests.test_sae_montagem import _ret_download_assinado

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"
NFCE_RJ = "33261007797579000376650010000001231000001232"
NFCE_OUTRO_CNPJ = "35261011222333000181650010000001231000001233"

AGORA = datetime(2026, 12, 2, 10, 0, tzinfo=TZ_BRASILIA)


@dataclass
class FakeCert:
    documento: str = CNPJ_EMPRESA
    expirado: bool = False


def _target(uf: str = "SP", cnpj: str = CNPJ_EMPRESA, expirado: bool = False) -> EmpresaTarget:
    return EmpresaTarget(certificado=FakeCert(cnpj, expirado), uf=uf, ambiente=1, nome="Empresa")


def _resp(c_stat: str, chaves: list[str] | None = None, ult: str = "") -> ListagemResponse:
    return ListagemResponse(c_stat, "motivo", list(chaves or []), ult, "<raw/>")


def _montar(tmp_path, monkeypatch, respostas):
    """Instala um SaeClient falso que devolve `respostas` em ordem (a última se repete)."""
    chamadas: list[str] = []
    docs_certs: list[str] = []

    class FakeSaeClient:
        def __init__(self, certificado, timeout=35) -> None:
            docs_certs.append(certificado.documento)

        def listar_chaves(self, ambiente, dh_inicial, dh_final=None):
            chamadas.append(dh_inicial)
            i = min(len(chamadas) - 1, len(respostas) - 1)
            return respostas[i]

        def baixar_xml(self, ambiente, chave):
            # O download não é o foco destes testes: "serviço paralisado" encerra a execução
            # e deixa as chaves pendentes, como a listagem as deixou.
            return DownloadResponse("108", "paralisado", "1", "SP", None, "", "", [], "<raw/>")

    monkeypatch.setattr("src.nfce_sae_worker.SaeClient", FakeSaeClient)
    monkeypatch.setattr("src.nfce_sae_worker.time.sleep", lambda _s: None)
    monkeypatch.setattr("src.nfce_sae_worker._agora", lambda: AGORA)
    storage = FiscalStorage(tmp_path / "w.db")
    return storage, chamadas, docs_certs


def _rodar(worker: NfceSaeWorker):
    logs: list[tuple[str, str]] = []
    resumos: list[dict] = []
    worker.log_msg.connect(lambda n, m: logs.append((n, m)))
    worker.finished_summary.connect(resumos.append)
    worker.run()
    assert len(resumos) == 1
    return resumos[0], logs


def _worker(storage, tmp_path, targets, modo="listar_e_baixar"):
    return NfceSaeWorker(targets, storage, tmp_path / "out", modo=modo)


def test_calcular_inicio():
    agora = datetime(2026, 12, 2, 10, 0, tzinfo=TZ_BRASILIA)
    assert calcular_inicio("", agora) == "2026-08-25T10:00"
    assert calcular_inicio("2026-11-30T08:00", agora) == "2026-11-27T08:00"
    assert calcular_inicio("2026-01-01T00:00", agora) == "2026-08-25T10:00"
    assert calcular_inicio("lixo", agora) == "2026-08-25T10:00"


def test_listagem_pagina_no_101_e_grava_cursor(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(
        tmp_path,
        monkeypatch,
        [_resp("101", [NFCE_SP], "2026-10-20T23:59:10"), _resp("100", [NFCE_SP_2])],
    )
    worker = _worker(storage, tmp_path, [_target()])
    atualizacoes: list[int] = []
    worker.fila_atualizada.connect(lambda: atualizacoes.append(1))
    resumo, _logs = _rodar(worker)

    assert chamadas == ["2026-08-25T10:00", "2026-10-20T23:59"]
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 2
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == "2026-12-02T10:00"
    assert resumo["Listadas"] == 2 and resumo["Enfileiradas"] == 2
    assert resumo["Empresas"] == 1 and resumo["Erros"] == 0
    assert len(atualizacoes) == 2


def test_listagem_para_quando_data_nao_avanca(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(
        tmp_path, monkeypatch, [_resp("101", [NFCE_SP], "2026-08-25T10:00:30")]
    )
    resumo, _logs = _rodar(_worker(storage, tmp_path, [_target()]))

    assert len(chamadas) == 1 and resumo["Erros"] == 1
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == ""


def test_listagem_nao_enfileira_o_que_ja_esta_no_catalogo(tmp_path, monkeypatch):
    storage, _chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("100", [NFCE_SP, NFCE_SP_2])])
    xml = (
        '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
        '<NFe xmlns="http://www.portalfiscal.inf.br/nfe">'
        f'<infNFe Id="NFe{NFCE_SP}" versao="4.00">'
        "<ide><mod>65</mod><serie>1</serie><nNF>123</nNF>"
        "<dhEmi>2026-10-01T08:49:36-03:00</dhEmi><tpNF>1</tpNF></ide>"
        f"<emit><CNPJ>{CNPJ_EMPRESA}</CNPJ><xNome>EMITENTE TESTE</xNome></emit>"
        "<total><ICMSTot><vNF>10.00</vNF></ICMSTot></total>"
        "</infNFe></NFe>"
        '<protNFe versao="4.00"><infProt><nProt>135260000001234</nProt></infProt></protNFe>'
        "</nfeProc>"
    ).encode("utf-8")
    storage.upsert_documento(parse_xml_document(xml), "", CNPJ_EMPRESA, 1, xml_bytes=xml)

    resumo, _logs = _rodar(_worker(storage, tmp_path, [_target()]))

    assert storage.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP_2]
    assert resumo["Listadas"] == 2 and resumo["Enfileiradas"] == 1


def test_104_refaz_uma_vez_sem_cursor(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("104"), _resp("107")])
    storage.set_config(f"sae_cursor:{CNPJ_EMPRESA}:1", "2026-11-30T08:00")
    resumo, _logs = _rodar(_worker(storage, tmp_path, [_target()]))

    assert chamadas == ["2026-11-27T08:00", "2026-08-25T10:00"]
    assert resumo["Erros"] == 0
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == "2026-12-02T10:00"


def test_empresa_fora_de_sp_e_pulada(tmp_path, monkeypatch):
    storage, chamadas, certs = _montar(tmp_path, monkeypatch, [_resp("107")])
    resumo, logs = _rodar(_worker(storage, tmp_path, [_target(uf="RJ")]))

    assert chamadas == [] and certs == []
    assert any(n == "INFO" and "SP" in m for n, m in logs)
    assert resumo["Erros"] == 0


def test_certificado_vencido_e_pulado(tmp_path, monkeypatch):
    storage, chamadas, certs = _montar(tmp_path, monkeypatch, [_resp("107")])
    outro = "11222333000181"
    resumo, logs = _rodar(
        _worker(storage, tmp_path, [_target(expirado=True), _target(cnpj=outro)])
    )

    assert certs == [outro]
    assert len(chamadas) == 1
    assert any(n == "WARN" and "vencido" in m for n, m in logs)
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == ""
    assert storage.get_config(f"sae_cursor:{outro}:1") == "2026-12-02T10:00"
    assert resumo["Erros"] == 0


def test_modo_so_baixar_nao_lista(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("107")])
    _rodar(_worker(storage, tmp_path, [_target()], modo="so_baixar"))

    assert chamadas == []


def test_cooldown_ativo_encerra_sem_chamar(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("107")])
    ate = (AGORA + timedelta(minutes=30)).isoformat()
    storage.set_config("sae_cooldown_ate", ate)
    resumo, logs = _rodar(_worker(storage, tmp_path, [_target()]))

    assert chamadas == []
    assert any(n == "WARN" and "30 min" in m for n, m in logs)
    assert resumo["Empresas"] == 0


def test_defeito_de_requisicao_na_listagem_encerra(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("215")])
    outro = "11222333000181"
    resumo, logs = _rodar(_worker(storage, tmp_path, [_target(), _target(cnpj=outro)]))

    assert len(chamadas) == 1
    assert resumo["Erros"] == 1
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == ""
    assert any(n == "ERR" and "215" in m for n, m in logs)


# ---- Task 8: download, recuo do 656 e erros ----


def _dl(
    c_stat: str = "200", chave: str = NFCE_SP, eventos: int = 0, com_nfe: bool = True, **variacoes
) -> DownloadResponse:
    """`variacoes` vão para `_ret_download_assinado` (n_prot, emitente, filho_evento)."""
    if c_stat == "200":
        return parse_download_response(_ret_download_assinado(chave, eventos, com_nfe, **variacoes))
    return DownloadResponse(c_stat, "motivo", "1", "SP_NFCE_1.0", None, "", "", [], "<raw/>")


def _montar_dl(tmp_path, monkeypatch, respostas):
    """SaeClient falso de download. Cada item de `respostas` é uma resposta, uma exceção ou uma função sem
    argumentos (executada no momento da chamada). A última se repete."""
    chamadas: list[str] = []
    esperas: list[float] = []

    class FakeSaeClient:
        def __init__(self, certificado, timeout=35) -> None:
            pass

        def baixar_xml(self, ambiente, chave):
            chamadas.append(chave)
            item = respostas[min(len(chamadas) - 1, len(respostas) - 1)]
            if callable(item):
                item = item()
            if isinstance(item, Exception):
                raise item
            return item

    original = NfceSaeWorker._esperar

    def esperar_registrando(self, segundos):
        esperas.append(segundos)
        return original(self, segundos)

    monkeypatch.setattr("src.nfce_sae_worker.SaeClient", FakeSaeClient)
    monkeypatch.setattr("src.nfce_sae_worker.time.sleep", lambda _s: None)
    monkeypatch.setattr("src.nfce_sae_worker._agora", lambda: AGORA)
    monkeypatch.setattr(NfceSaeWorker, "_esperar", esperar_registrando)
    storage = FiscalStorage(tmp_path / "w.db")
    return storage, chamadas, esperas


def _fila(storage, *chaves: str) -> None:
    storage.enfileirar(list(chaves), CNPJ_EMPRESA, 1, "65", "sae", "listagem")


def _longas(esperas: list[float]) -> list[float]:
    return [e for e in esperas if e >= 60]


def _baixador(storage, tmp_path):
    return _worker(storage, tmp_path, [_target()], modo="so_baixar")


def test_baixa_grava_e_marca(tmp_path, monkeypatch):
    storage, _chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl(eventos=1)])
    _fila(storage, NFCE_SP)
    atualizacoes: list[int] = []
    worker = _baixador(storage, tmp_path)
    worker.fila_atualizada.connect(lambda: atualizacoes.append(1))
    resumo, _logs = _rodar(worker)

    saida = tmp_path / "out"
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 1
    assert storage.has_full_xml(NFCE_SP)
    doc = storage.list_documentos(empresa_cnpj=CNPJ_EMPRESA, categoria="NFCe_Saida")[0]
    assert Path(doc["arquivo_path"]).is_file() and "NFCe_Saida" in doc["arquivo_path"]
    assert (saida / CNPJ_EMPRESA / "SAE_Bruto" / "2026-10" / f"{NFCE_SP}.xml").is_file()
    assert resumo["NFCe_Saida"] == 1 and resumo["Eventos"] == 1
    assert atualizacoes


def test_656_espera_aumenta_intervalo_e_retoma(tmp_path, monkeypatch):
    storage, chamadas, esperas = _montar_dl(tmp_path, monkeypatch, [_dl("656"), _dl()])
    _fila(storage, NFCE_SP)
    _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 2
    assert _longas(esperas) == [300]  # 5 minutos
    assert storage.get_config("sae_intervalo_seg") == "3.0"
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 1
    assert storage.get_config("sae_recuo_min") == "0" and storage.get_config("sae_cooldown_ate") == ""


def test_recuo_cresce_e_terceiro_656_encerra(tmp_path, monkeypatch):
    storage, chamadas, esperas = _montar_dl(tmp_path, monkeypatch, [_dl("656")])
    _fila(storage, NFCE_SP, NFCE_SP_2)
    resumo, _logs = _rodar(_baixador(storage, tmp_path))

    assert _longas(esperas) == [300, 600]
    assert len(chamadas) == 3
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 2
    assert storage.get_config("sae_cooldown_ate") != ""
    assert resumo["Empresas"] == 1


def test_parada_durante_espera_do_656(tmp_path, monkeypatch):
    estado = {"viu_656": False}

    def primeiro_656():
        estado["viu_656"] = True
        return _dl("656")

    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [primeiro_656])
    _fila(storage, NFCE_SP)
    worker = _baixador(storage, tmp_path)
    # pede a parada só na espera longa do 656, não na pausa curta entre chamadas
    monkeypatch.setattr(
        "src.nfce_sae_worker.time.sleep", lambda _s: worker.request_stop() if estado["viu_656"] else None
    )
    _rodar(worker)

    assert len(chamadas) == 1
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 1
    assert storage.get_config("sae_cooldown_ate") != ""


def test_207_vira_fora_prazo_e_nao_repete(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl("207")])
    _fila(storage, NFCE_SP)
    resumo, _logs = _rodar(_baixador(storage, tmp_path))
    _rodar(_baixador(storage, tmp_path))

    assert storage.contar_fila("sae", CNPJ_EMPRESA)["fora_prazo"] == 1 and len(chamadas) == 1
    assert resumo["Fora_Prazo"] == 1


def test_203_204_205_viram_erro_com_motivo(tmp_path, monkeypatch):
    resposta = _dl("205")
    resposta.x_motivo = "Rejeição: Chave não encontrada"
    storage, _chamadas, _ = _montar_dl(tmp_path, monkeypatch, [resposta])
    _fila(storage, NFCE_SP)
    resumo, _logs = _rodar(_baixador(storage, tmp_path))

    linha = storage.listar_fila("sae", status="erro")[0]
    assert (linha["c_stat"], linha["detalhe"]) == ("205", "Rejeição: Chave não encontrada")
    assert resumo["Erros"] == 1


def test_falha_de_rede_tenta_3_vezes(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [SefazClientError("sem rede")])
    _fila(storage, NFCE_SP)
    resumo, _logs = _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 3 and storage.contar_fila("sae", CNPJ_EMPRESA)["erro"] == 1
    assert storage.listar_fila("sae", status="erro")[0]["detalhe"] == "falha de rede"
    assert resumo["Erros"] == 1


def test_200_sem_nfe_vira_erro_e_segue(tmp_path, monkeypatch):
    storage, _chamadas, _ = _montar_dl(
        tmp_path, monkeypatch, [_dl(com_nfe=False), _dl(chave=NFCE_SP_2)]
    )
    _fila(storage, NFCE_SP, NFCE_SP_2)
    _rodar(_baixador(storage, tmp_path))

    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 0, "baixado": 1, "fora_prazo": 0, "erro": 1}
    assert storage.listar_fila("sae", status="erro")[0]["detalhe"] == "resposta sem NFe"


def test_falha_ao_gravar_uma_nota_nao_para_as_outras(tmp_path, monkeypatch):
    storage, _chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl(), _dl(chave=NFCE_SP_2)])
    _fila(storage, NFCE_SP, NFCE_SP_2)
    original = nfce_sae_worker.save_xml_organized
    chamadas_save: list[int] = []

    def falha_na_primeira(*args, **kwargs):
        chamadas_save.append(1)
        if len(chamadas_save) == 1:
            raise OSError("disco cheio")
        return original(*args, **kwargs)

    monkeypatch.setattr("src.nfce_sae_worker.save_xml_organized", falha_na_primeira)
    _rodar(_baixador(storage, tmp_path))

    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 0, "baixado": 1, "fora_prazo": 0, "erro": 1}
    assert "disco cheio" in storage.listar_fila("sae", status="erro")[0]["detalhe"]


def test_retoma_depois_de_interrupcao(tmp_path, monkeypatch):
    holder: dict[str, NfceSaeWorker] = {}

    def primeira_e_parar():
        holder["w"].request_stop()
        return _dl(chave=NFCE_SP)

    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [primeira_e_parar, _dl(chave=NFCE_SP_2)])
    _fila(storage, NFCE_SP, NFCE_SP_2)
    holder["w"] = _baixador(storage, tmp_path)
    _rodar(holder["w"])
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 1, "baixado": 1, "fora_prazo": 0, "erro": 0}

    _rodar(_baixador(storage, tmp_path))

    assert chamadas == [NFCE_SP, NFCE_SP_2]  # nenhuma chave baixada duas vezes
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 2


def test_erro_de_montagem_da_requisicao_encerra(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl("215")])
    _fila(storage, NFCE_SP, NFCE_SP_2)
    resumo, logs = _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 1
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 2
    assert resumo["Erros"] == 1
    assert any(n == "ERR" and "215" in m and "<raw/>" in m for n, m in logs)


def test_282_no_download_pula_a_empresa(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl("282")])
    _fila(storage, NFCE_SP, NFCE_SP_2)
    resumo, logs = _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 1
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 2, "baixado": 0, "fora_prazo": 0, "erro": 0}
    assert any(n == "WARN" and "282" in m for n, m in logs)
    assert resumo["Erros"] == 0


def test_656_intercalado_com_rejeicao_ainda_encerra(tmp_path, monkeypatch):
    respostas = [_dl("656"), _dl("205"), _dl("656"), _dl("205"), _dl("656")]
    storage, chamadas, esperas = _montar_dl(tmp_path, monkeypatch, respostas)
    _fila(storage, NFCE_SP, NFCE_SP_2, NFCE_ALFA)
    _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 5
    assert _longas(esperas) == [300, 600]
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 1, "baixado": 0, "fora_prazo": 0, "erro": 2}
    assert storage.get_config("sae_cooldown_ate") != ""


def _duas_empresas(tmp_path, monkeypatch, resposta):
    outro = "11222333000181"
    chave_outro = "35261011222333000181650010000001231000001233"
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [resposta])
    _fila(storage, NFCE_SP)
    storage.enfileirar([chave_outro], outro, 1, "65", "sae", "listagem")
    worker = _worker(storage, tmp_path, [_target(), _target(cnpj=outro)], modo="so_baixar")
    resumo, _logs = _rodar(worker)
    return storage, chamadas, resumo, outro


def test_terceiro_656_nao_chama_a_empresa_seguinte(tmp_path, monkeypatch):
    storage, chamadas, resumo, outro = _duas_empresas(tmp_path, monkeypatch, _dl("656"))

    assert chamadas == [NFCE_SP] * 3
    assert resumo["Empresas"] == 1
    assert storage.contar_fila("sae", outro)["pendente"] == 1


def test_108_no_download_nao_chama_a_empresa_seguinte(tmp_path, monkeypatch):
    storage, chamadas, _resumo, outro = _duas_empresas(tmp_path, monkeypatch, _dl("108"))

    assert chamadas == [NFCE_SP]
    assert storage.contar_fila("sae", outro)["pendente"] == 1


# ---- revisão final ----


def test_segundo_worker_nao_roda_enquanto_o_primeiro_detem_a_trava(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl()])
    _fila(storage, NFCE_SP)
    trava = nfce_sae_worker._TRAVA_EXECUCAO
    assert trava.acquire(blocking=False)
    try:
        _resumo, logs = _rodar(_baixador(storage, tmp_path))
    finally:
        trava.release()

    assert chamadas == []
    assert ("WARN", "Já existe uma execução do SAE em andamento.") in logs
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 1

    _rodar(_baixador(storage, tmp_path))

    assert chamadas == [NFCE_SP]
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 1


def _baixar_uma_com_erro(tmp_path, monkeypatch, resposta: DownloadResponse, detalhe: str) -> None:
    """Baixa NFCE_SP com `resposta` e confere: erro com o detalhe, nada no catálogo, bruta guardada."""
    storage, _chamadas, _ = _montar_dl(tmp_path, monkeypatch, [resposta])
    _fila(storage, NFCE_SP)
    resumo, _logs = _rodar(_baixador(storage, tmp_path))

    linha = storage.listar_fila("sae", status="erro")[0]
    assert (linha["chave"], linha["detalhe"]) == (NFCE_SP, detalhe)
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["erro"] == 1
    assert not storage.has_full_xml(NFCE_SP)
    assert storage.list_documentos(empresa_cnpj=CNPJ_EMPRESA) == []
    assert (tmp_path / "out" / CNPJ_EMPRESA / "SAE_Bruto" / "2026-10" / f"{NFCE_SP}.xml").is_file()
    assert resumo["Erros"] == 1 and resumo["NFCe_Saida"] == 0


def test_evento_nao_reconhecido_vira_erro_e_guarda_a_bruta(tmp_path, monkeypatch):
    filho = '<eventoDesconhecido xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00"/>'
    _baixar_uma_com_erro(
        tmp_path, monkeypatch, _dl(eventos=1, filho_evento=filho), "procEventoNFe sem elemento evento"
    )


def test_nprot_vazio_vira_erro(tmp_path, monkeypatch):
    _baixar_uma_com_erro(tmp_path, monkeypatch, _dl(n_prot=""), "resposta sem nProt")


def test_nfe_de_outra_chave_vira_erro(tmp_path, monkeypatch):
    _baixar_uma_com_erro(
        tmp_path, monkeypatch, _dl(chave=NFCE_SP_2), "NFe devolvida tem chave diferente da pedida"
    )


def test_nfe_de_outro_emitente_vira_erro(tmp_path, monkeypatch):
    _baixar_uma_com_erro(
        tmp_path,
        monkeypatch,
        _dl(emitente="11222333000181"),
        "NFe devolvida não é NFC-e de emissão própria da empresa",
    )


def test_evento_malformado_nao_grava_a_nota(tmp_path, monkeypatch):
    filho = '<evento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00"/>'
    _baixar_uma_com_erro(tmp_path, monkeypatch, _dl(eventos=1, filho_evento=filho), "evento sem infEvento")


def test_resposta_sem_nfe_guarda_a_bruta(tmp_path, monkeypatch):
    _baixar_uma_com_erro(tmp_path, monkeypatch, _dl(com_nfe=False), "resposta sem NFe")


def test_listagem_ignora_chave_malformada(tmp_path, monkeypatch):
    storage, _chamadas, _ = _montar(tmp_path, monkeypatch, [_resp("100", [NFCE_SP, "../x", "123"])])
    resumo, logs = _rodar(_worker(storage, tmp_path, [_target()]))

    assert [linha["chave"] for linha in storage.listar_fila("sae")] == [NFCE_SP]
    assert resumo["Listadas"] == 3 and resumo["Enfileiradas"] == 1
    assert any(n == "WARN" and "2 chave(s)" in m for n, m in logs)


_FALHAS_SEGUIDAS = "Falhas de comunicação seguidas com a SEFAZ; execução encerrada."


def test_falhas_de_comunicacao_seguidas_encerram(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [SefazClientError("HTTP 403")])
    _fila(storage, NFCE_SP, NFCE_SP_2, NFCE_ALFA, NFCE_RJ, NFCE_OUTRO_CNPJ)
    resumo, logs = _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 9
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 2, "baixado": 0, "fora_prazo": 0, "erro": 3}
    assert {linha["detalhe"] for linha in storage.listar_fila("sae", status="erro")} == {"falha de rede"}
    assert ("ERR", _FALHAS_SEGUIDAS) in logs
    assert resumo["Erros"] == 3


def test_resposta_com_cstat_zera_falhas_de_comunicacao(tmp_path, monkeypatch):
    falha = SefazClientError("HTTP 503")
    respostas = [falha] * 6 + [_dl("205")] + [falha] * 6
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, respostas)
    _fila(storage, NFCE_SP, NFCE_SP_2, NFCE_ALFA, NFCE_RJ, NFCE_OUTRO_CNPJ)
    _resumo, logs = _rodar(_baixador(storage, tmp_path))

    assert len(chamadas) == 13
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 0, "baixado": 0, "fora_prazo": 0, "erro": 5}
    assert ("ERR", _FALHAS_SEGUIDAS) not in logs


def test_excecao_inesperada_e_registrada(tmp_path, monkeypatch):
    storage, chamadas, _ = _montar_dl(tmp_path, monkeypatch, [_dl()])
    _fila(storage, NFCE_SP)

    def banco_travado(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(storage, "proximas_pendentes", banco_travado)
    resumo, logs = _rodar(_baixador(storage, tmp_path))

    assert chamadas == []
    assert any(n == "ERR" and "database is locked" in m for n, m in logs)
    assert resumo["Erros"] >= 1
    # a trava foi liberada mesmo com a exceção
    assert nfce_sae_worker._TRAVA_EXECUCAO.acquire(blocking=False)
    nfce_sae_worker._TRAVA_EXECUCAO.release()
