from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from src.nfce_sae_worker import TZ_BRASILIA, NfceSaeWorker, calcular_inicio
from src.sae_client import ListagemResponse
from src.storage import FiscalStorage
from src.workers import EmpresaTarget
from src.xml_processor import parse_xml_document

CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"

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
