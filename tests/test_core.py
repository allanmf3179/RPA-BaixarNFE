"""Testes automatizados do RPA Fiscal XML Downloader."""

from __future__ import annotations

import base64
import datetime
import gzip
import os
import re
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import DigestAlgorithm, SignatureConfiguration, SignatureMethod, XMLVerifier

from src.certificado import CertificadoError, carregar_certificado_bytes, carregar_certificado_pfx
from src.config import AMBIENTE_HOMOLOGACAO, AMBIENTE_PRODUCAO
from src.organizer import extrair_chaves_e_numeros_planilha, organizar_pasta_xml
from src.portal_scraper import (
    PORTAL_ORIGINS,
    build_client_certificates_for_playwright,
    ingest_portal_directory,
    processar_arquivo_baixado_portal,
)
from src.sefaz_client import (
    DistDFeResponse,
    DocZipItem,
    EventoResponse,
    build_consulta_protocolo_soap,
    build_cte_dist_soap,
    build_manifestacao_soap,
    build_nfe_dist_soap,
    parse_consulta_protocolo_response,
    parse_dist_response,
    parse_evento_response,
)
from src.storage import FiscalStorage, protect_secret, unprotect_secret
from src.workers import DownloadWorker, EmpresaTarget, MAX_CONS_CH_PER_HOUR
from src.xml_processor import parse_xml_document, save_xml_organized


EMPRESA_CNPJ = "07797579000376"
FORNECEDOR_CNPJ = "02684571000118"
CHAVE_NFE_ENTRADA = "26261002684571000118551030000162571010333009"
CHAVE_NFE_SAIDA = "35261007797579000376550000000234771409689009"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"
CHAVE_CTE = "35261011222333000144570010000001231000001234"


def _create_test_pfx(tmp_path: Path, password: str = "1234") -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
            x509.NameAttribute(NameOID.COMMON_NAME, f"EMPRESA TESTE LTDA:{EMPRESA_CNPJ}"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    pfx_bytes = pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(password.encode("utf-8")),
    )
    pfx_path = tmp_path / "test_cert.pfx"
    pfx_path.write_bytes(pfx_bytes)
    return pfx_path


def _sample_nfe_xml(chave: str, emit_cnpj: str, dest_cnpj: str, tp_nf: str, numero: str) -> bytes:
    return (
        f'<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
        f'<NFe xmlns="http://www.portalfiscal.inf.br/nfe">'
        f'<infNFe Id="NFe{chave}" versao="4.00">'
        f"<ide><mod>55</mod><serie>1</serie><nNF>{numero}</nNF>"
        f"<dhEmi>2026-10-01T08:49:36-03:00</dhEmi><tpNF>{tp_nf}</tpNF></ide>"
        f"<emit><CNPJ>{emit_cnpj}</CNPJ><xNome>EMITENTE TESTE</xNome></emit>"
        f"<dest><CNPJ>{dest_cnpj}</CNPJ><xNome>DESTINATARIO TESTE</xNome></dest>"
        f"<total><ICMSTot><vNF>1500.50</vNF></ICMSTot></total>"
        f"</infNFe></NFe>"
        f"<protNFe versao=\"4.00\"><infProt><nProt>135260000001234</nProt></infProt></protNFe>"
        f"</nfeProc>"
    ).encode("utf-8")


def _sample_cte_xml(chave: str) -> bytes:
    return (
        f'<cteProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/cte">'
        f'<CTe xmlns="http://www.portalfiscal.inf.br/cte">'
        f'<infCte Id="CTe{chave}" versao="4.00">'
        f"<ide><mod>57</mod><serie>1</serie><nCT>123</nCT>"
        f"<dhEmi>2026-10-05T14:20:00-03:00</dhEmi></ide>"
        f"<emit><CNPJ>11222333000144</CNPJ><xNome>TRANSPORTADORA XYZ</xNome></emit>"
        f"<rem><CNPJ>{FORNECEDOR_CNPJ}</CNPJ><xNome>REMETENTE</xNome></rem>"
        f"<dest><CNPJ>{EMPRESA_CNPJ}</CNPJ><xNome>HOMACC</xNome></dest>"
        f"<vPrest><vTPrest>320.00</vTPrest></vPrest>"
        f"</infCte></CTe>"
        f'<protCTe versao="4.00"><infProt><nProt>135260000099999</nProt></infProt></protCTe>'
        f"</cteProc>"
    ).encode("utf-8")


def _sample_res_nfe(chave: str) -> bytes:
    return (
        f'<resNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">'
        f"<chNFe>{chave}</chNFe>"
        f"<CNPJ>{FORNECEDOR_CNPJ}</CNPJ>"
        f"<xNome>FORNECEDOR RESUMO</xNome>"
        f"<dhEmi>2026-10-10T11:00:00-03:00</dhEmi>"
        f"<tpNF>1</tpNF><vNF>980.00</vNF><nProt>135260000077777</nProt>"
        f"</resNFe>"
    ).encode("utf-8")


def test_certificado_load_and_pem_cleanup(tmp_path: Path) -> None:
    pfx = _create_test_pfx(tmp_path, "segredo123")
    cert = carregar_certificado_pfx(pfx, "segredo123")
    assert cert.cnpj == EMPRESA_CNPJ
    assert "EMPRESA TESTE LTDA" in cert.titular
    assert not cert.expirado

    with cert.pem_files() as (cert_p, key_p):
        assert os.path.exists(cert_p)
        assert os.path.exists(key_p)
    assert not os.path.exists(cert_p)
    assert not os.path.exists(key_p)

    with pytest.raises(CertificadoError):
        carregar_certificado_pfx(pfx, "senha_errada")


def test_soap_builders_and_xmldsig_signature(tmp_path: Path) -> None:
    pfx = _create_test_pfx(tmp_path, "1234")
    cert = carregar_certificado_pfx(pfx, "1234")

    nfe_soap = build_nfe_dist_soap(AMBIENTE_PRODUCAO, "35", EMPRESA_CNPJ, ult_nsu="10")
    assert b"nfeDistDFeInteresse" in nfe_soap
    assert b"<ultNSU>000000000000010</ultNSU>" in nfe_soap

    cte_soap = build_cte_dist_soap(AMBIENTE_HOMOLOGACAO, "35", EMPRESA_CNPJ, ch_cte=CHAVE_CTE)
    assert b"cteDistDFeInteresse" in cte_soap
    assert f"<chCTe>{CHAVE_CTE}</chCTe>".encode() in cte_soap

    prot_soap = build_consulta_protocolo_soap(CHAVE_NFE_SAIDA, AMBIENTE_PRODUCAO)
    assert b"<xServ>CONSULTAR</xServ>" in prot_soap

    evt_soap = build_manifestacao_soap(cert, EMPRESA_CNPJ, CHAVE_NFE_ENTRADA, tp_evento="210210")
    assert b"ds:Signature" not in evt_soap
    assert b"<Signature xmlns=\"http://www.w3.org/2000/09/xmldsig#\">" in evt_soap

    # Extrai <envEvento> (como recebido por nfeDadosMsg no WebService ASMX da SEFAZ)
    m_env = re.search(r"(<envEvento\b.*</envEvento>)", evt_soap.decode("utf-8"), re.DOTALL)
    assert m_env is not None
    env_root = etree.fromstring(m_env.group(1).encode("utf-8"))
    evento_node = env_root.xpath(".//*[local-name()='evento']")[0]
    verified = XMLVerifier().verify(
        evento_node,
        x509_cert=cert.certificate,
        expect_config=SignatureConfiguration(
            signature_methods={SignatureMethod.RSA_SHA1},
            digest_algorithms={DigestAlgorithm.SHA1},
        ),
    )
    assert verified.signed_xml is not None


def test_parse_dist_response_doczip() -> None:
    nfe_bytes = _sample_nfe_xml(CHAVE_NFE_ENTRADA, FORNECEDOR_CNPJ, EMPRESA_CNPJ, "1", "16257")
    res_bytes = _sample_res_nfe(CHAVE_NFE_ENTRADA)
    b64_nfe = base64.b64encode(gzip.compress(nfe_bytes)).decode("ascii")
    b64_res = base64.b64encode(gzip.compress(res_bytes)).decode("ascii")

    soap_resp = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
        "<soap:Body><nfeDistDFeInteresseResponse><nfeDistDFeInteresseResult>"
        '<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">'
        "<cStat>138</cStat><xMotivo>Documento localizado</xMotivo>"
        "<ultNSU>000000000000002</ultNSU><maxNSU>000000000000010</maxNSU>"
        "<loteDistDFeInt>"
        f'<docZip NSU="000000000000001" schema="resNFe_v1.01.xsd">{b64_res}</docZip>'
        f'<docZip NSU="000000000000002" schema="procNFe_v4.00.xsd">{b64_nfe}</docZip>'
        "</loteDistDFeInt></retDistDFeInt>"
        "</nfeDistDFeInteresseResult></nfeDistDFeInteresseResponse></soap:Body></soap:Envelope>"
    )
    parsed = parse_dist_response(soap_resp)
    assert parsed.c_stat == "138"
    assert parsed.ult_nsu == "000000000000002"
    assert len(parsed.documentos) == 2
    assert b"resNFe" in parsed.documentos[0].xml_bytes
    assert b"nfeProc" in parsed.documentos[1].xml_bytes


def test_parse_evento_and_protocolo_responses() -> None:
    evt_xml = (
        '<retEnvEvento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00">'
        "<cStat>128</cStat><xMotivo>Lote de Evento Processado</xMotivo>"
        "<retEvento><infEvento><cStat>135</cStat><xMotivo>Evento registrado e vinculado a NF-e</xMotivo>"
        f"<chNFe>{CHAVE_NFE_ENTRADA}</chNFe><tpEvento>210210</tpEvento><nProt>891260000001111</nProt>"
        "</infEvento></retEvento></retEnvEvento>"
    )
    ev = parse_evento_response(evt_xml)
    assert ev.c_stat_lote == "128"
    assert ev.c_stat_evento == "135"
    assert ev.n_prot == "891260000001111"

    prot_xml = (
        '<retConsSitNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
        f"<cStat>100</cStat><xMotivo>Autorizado o uso da NF-e</xMotivo><chNFe>{CHAVE_NFE_SAIDA}</chNFe>"
        "<protNFe><infProt><nProt>135260000022222</nProt><dhRecbto>2026-10-01T08:50:00-03:00</dhRecbto></infProt></protNFe>"
        "</retConsSitNFe>"
    )
    pr = parse_consulta_protocolo_response(prot_xml)
    assert pr.c_stat == "100"
    assert pr.n_prot == "135260000022222"


def test_xml_classification_storage_and_organizer(tmp_path: Path) -> None:
    storage = FiscalStorage(tmp_path / "test.db")
    out_dir = tmp_path / "out"
    src_dir = tmp_path / "src_xmls"
    src_dir.mkdir()

    # 1. NF-e Entrada (terceiro -> empresa)
    xml_ent = _sample_nfe_xml(CHAVE_NFE_ENTRADA, FORNECEDOR_CNPJ, EMPRESA_CNPJ, "1", "16257")
    # 2. NF-e Saída (empresa tpNF=1 -> cliente)
    xml_sai = _sample_nfe_xml(CHAVE_NFE_SAIDA, EMPRESA_CNPJ, "19423465000183", "1", "23477")
    # 3. NF-e Entrada Própria (empresa tpNF=0, retorno/devolução)
    chave_ent_prop = "35261007797579000376550000000234781960110000"
    xml_ent_prop = _sample_nfe_xml(chave_ent_prop, EMPRESA_CNPJ, "02747290000167", "0", "23478")
    # 4. CT-e
    xml_cte = _sample_cte_xml(CHAVE_CTE)

    (src_dir / "ent.xml").write_bytes(xml_ent)
    (src_dir / "sai.xml").write_bytes(xml_sai)
    (src_dir / "ent_prop.xml").write_bytes(xml_ent_prop)
    (src_dir / "cte.xml").write_bytes(xml_cte)

    res = organizar_pasta_xml(src_dir, out_dir, EMPRESA_CNPJ, storage=storage)
    assert res.total_xmls == 4
    assert res.classificados["NFe_Entrada"] == 2
    assert res.classificados["NFe_Saida"] == 1
    assert res.classificados["CTe"] == 1

    # Padrão tipo_mes: <out>/<CNPJ>/<Categoria>/<AAAA-MM>/<arquivo>.xml
    assert (out_dir / EMPRESA_CNPJ / "NFe_Entrada" / "2026-10" / f"{CHAVE_NFE_ENTRADA}.xml").is_file()
    assert (out_dir / EMPRESA_CNPJ / "NFe_Entrada" / "2026-10" / f"{chave_ent_prop}.xml").is_file()
    assert (out_dir / EMPRESA_CNPJ / "NFe_Saida" / "2026-10" / f"{CHAVE_NFE_SAIDA}.xml").is_file()
    assert (out_dir / EMPRESA_CNPJ / "CTe" / "2026-10" / f"{CHAVE_CTE}.xml").is_file()

    # Modo tipo_direto e mes_tipo
    parsed_sai = parse_xml_document(xml_sai, empresa_cnpj=EMPRESA_CNPJ)
    p_direto = save_xml_organized(xml_sai, parsed_sai, tmp_path / "out_dir", EMPRESA_CNPJ, estrutura_pastas="tipo_direto")
    assert p_direto == tmp_path / "out_dir" / EMPRESA_CNPJ / "NFe_Saida" / f"{CHAVE_NFE_SAIDA}.xml"
    p_mes = save_xml_organized(xml_sai, parsed_sai, tmp_path / "out_mes", EMPRESA_CNPJ, estrutura_pastas="mes_tipo")
    assert p_mes == tmp_path / "out_mes" / EMPRESA_CNPJ / "2026-10" / "NFe_Saida" / f"{CHAVE_NFE_SAIDA}.xml"

    docs_sai = storage.list_documentos(empresa_cnpj=EMPRESA_CNPJ, categoria="NFe_Saida")
    assert len(docs_sai) == 1
    assert docs_sai[0]["numero"] == "23477"
    assert docs_sai[0]["tem_xml_db"] == 1

    # Remove o arquivo do disco e valida recuperação direto do SQLite (xml_gz)
    Path(docs_sai[0]["arquivo_path"]).unlink()
    recovered_xml = storage.get_documento_xml_bytes(docs_sai[0]["doc_key"])
    assert recovered_xml == xml_sai

    comps = storage.list_competencias(empresa_cnpj=EMPRESA_CNPJ)
    assert comps == ["2026-10"]
    assert len(storage.list_documentos(empresa_cnpj=EMPRESA_CNPJ, competencia="2026-10")) == 4
    assert len(storage.list_documentos(empresa_cnpj=EMPRESA_CNPJ, competencia="2026-11")) == 0

    xlsx_path = storage.export_to_excel(storage.list_documentos(), tmp_path / "export.xlsx")
    assert xlsx_path.is_file()

    # NSU + Cooldown
    storage.update_nsu_state(EMPRESA_CNPJ, 1, "nfe", "000000000000050", "000000000000100", cooldown_minutes=60)
    assert storage.get_remaining_cooldown_seconds(EMPRESA_CNPJ, 1, "nfe") > 3500
    storage.clear_cooldown(EMPRESA_CNPJ, 1, "nfe")
    assert storage.get_remaining_cooldown_seconds(EMPRESA_CNPJ, 1, "nfe") == 0


def test_real_arquivos_sample_read_only() -> None:
    """Valida leitura das planilhas reais da pasta Arquivos sem modificar os originais."""
    base = Path(r"e:\RPA-BaixarNFE\Arquivos\ARQUIVOS XML NFE ENVIADO PELA EMPRESA 092026")
    ent_xls = base / "entradas homac sp.xls"
    sai_xls = base / "saidas homac sp.xls"
    if ent_xls.is_file() and sai_xls.is_file():
        _, num_ent = extrair_chaves_e_numeros_planilha(ent_xls)
        _, num_sai = extrair_chaves_e_numeros_planilha(sai_xls)
        assert "23478" in num_ent
        assert "23477" in num_sai
        assert "23480" in num_sai


def test_multi_empresa_storage_dpapi_and_targets(tmp_path: Path) -> None:
    """Valida cadastro de múltiplas empresas com PFX salvo em BLOB no SQLite e worker multi-empresa."""
    enc = protect_secret("SenhaSuperSecreta#2026")
    assert enc != "SenhaSuperSecreta#2026"
    assert unprotect_secret(enc) == "SenhaSuperSecreta#2026"

    pfx1 = _create_test_pfx(tmp_path, "pass1")
    cert1 = carregar_certificado_pfx(pfx1, "pass1")
    assert len(cert1.pfx_bytes) > 100
    assert carregar_certificado_bytes(cert1.pfx_bytes, "pass1").documento == EMPRESA_CNPJ

    # Cria segundo certificado para outro CNPJ
    key2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    cnpj2 = "12345678000195"
    subj2 = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"FILIAL 2 LTDA:{cnpj2}")])
    cert_obj2 = (
        x509.CertificateBuilder()
        .subject_name(subj2)
        .issuer_name(subj2)
        .public_key(key2.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=180))
        .sign(key2, hashes.SHA256())
    )
    pfx2 = tmp_path / "cert2.pfx"
    pfx2.write_bytes(
        pkcs12.serialize_key_and_certificates(
            name=b"c2",
            key=key2,
            cert=cert_obj2,
            cas=None,
            encryption_algorithm=serialization.BestAvailableEncryption(b"pass2"),
        )
    )
    cert2 = carregar_certificado_pfx(pfx2, "pass2")

    storage = FiscalStorage(tmp_path / "multi.db")
    storage.upsert_empresa(
        cnpj=cert1.documento,
        razao_social=cert1.titular,
        pfx_path=pfx1,
        uf="SP",
        ambiente=1,
        apelido="Matriz",
        valido_ate=cert1.valido_ate.isoformat(),
        serial_number=cert1.serial_number,
        ativa=True,
        senha="pass1",
        salvar_senha=True,
        pfx_blob=cert1.pfx_bytes,
    )
    storage.upsert_empresa(
        cnpj=cert2.documento,
        razao_social=cert2.titular,
        pfx_path=pfx2,
        uf="RJ",
        ambiente=2,
        apelido="Filial RJ",
        valido_ate=cert2.valido_ate.isoformat(),
        serial_number=cert2.serial_number,
        ativa=False,
        senha="pass2",
        salvar_senha=False,
        pfx_blob=cert2.pfx_bytes,
    )

    # Apaga os arquivos .pfx originais do disco e valida carregamento direto do SQLite!
    pfx1.unlink()
    pfx2.unlink()
    cert1_from_db = storage.load_empresa_certificado(EMPRESA_CNPJ)
    assert cert1_from_db.documento == EMPRESA_CNPJ
    cert2_from_db = storage.load_empresa_certificado(cnpj2, senha_override="pass2")
    assert cert2_from_db.documento == cnpj2

    todas = storage.list_empresas()
    ativas = storage.list_empresas(apenas_ativas=True)
    assert len(todas) == 2
    assert todas[0]["pfx_size"] > 100
    assert len(ativas) == 1
    assert ativas[0]["cnpj"] == EMPRESA_CNPJ
    assert storage.get_empresa_senha(EMPRESA_CNPJ) == "pass1"
    assert storage.get_empresa_senha(cnpj2) is None

    storage.set_empresa_ativa(cnpj2, True)
    assert len(storage.list_empresas(apenas_ativas=True)) == 2

    worker = DownloadWorker(
        targets=[
            EmpresaTarget(cert1_from_db, "SP", 1, "Matriz"),
            EmpresaTarget(cert2_from_db, "RJ", 2, "Filial RJ"),
        ],
        storage=storage,
        output_dir=tmp_path / "out",
    )
    assert len(worker.targets) == 2

    storage.delete_empresa(cnpj2)
    assert len(storage.list_empresas()) == 1


def test_sefaz_rate_limit_distnsu_sweep_and_656_brake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Garante que o DownloadWorker usa distNSU após manifestar >5 notas e respeita o limite 20/h."""
    storage = FiscalStorage(tmp_path / "rate.db")
    pfx = _create_test_pfx(tmp_path, "1234")
    cert = carregar_certificado_pfx(pfx, "1234")

    # Testa contador de janela 60 min
    for _ in range(MAX_CONS_CH_PER_HOUR):
        storage.record_sefaz_query(EMPRESA_CNPJ, 1, "nfe", "consCh")
    cnt, wait_sec = storage.count_recent_queries(EMPRESA_CNPJ, 1, "nfe", "consCh")
    assert cnt == MAX_CONS_CH_PER_HOUR
    assert wait_sec > 3000

    # Cria 7 resNFe para garantir > MAX_AUTO_CONS_CH_BATCH (5) e validar que NÃO chama consChNFe em rajada
    res_docs = []
    full_docs = []
    for i in range(1, 8):
        ch = f"35261002684571000118550010000000{i:02d}10000000{i:02d}"[:44]
        res_docs.append(DocZipItem(nsu=f"{i:015d}", schema="resNFe_v1.01.xsd", xml_bytes=_sample_res_nfe(ch)))
        full_docs.append(
            DocZipItem(
                nsu=f"{100 + i:015d}",
                schema="procNFe_v4.00.xsd",
                xml_bytes=_sample_nfe_xml(ch, FORNECEDOR_CNPJ, EMPRESA_CNPJ, "1", str(i)),
            )
        )

    dist_calls: list[dict] = []

    class FakeSefazClient:
        def __init__(self, _cert) -> None:
            pass

        def consultar_nfe_dist(self, cnpj_ou_cpf, c_uf_autor, ambiente=1, ult_nsu=None, nsu=None, ch_nfe=None):
            dist_calls.append({"ult_nsu": ult_nsu, "ch_nfe": ch_nfe})
            if ch_nfe is not None:
                raise AssertionError("Não deve disparar consChNFe em rajada quando há >5 notas!")
            if len(dist_calls) == 1:
                return DistDFeResponse("138", "OK", "000000000000007", "000000000000007", "", res_docs)
            if len(dist_calls) == 2:
                return DistDFeResponse("138", "OK", "000000000000107", "000000000000107", "", full_docs)
            return DistDFeResponse("137", "Nenhum documento localizado", "000000000000107", "000000000000107", "", [])

        def enviar_manifestacao(self, cnpj_ou_cpf, ch_nfe, tp_evento="210210", ambiente=1, **_kw):
            return EventoResponse("128", "OK", "135", "Registrado", "123", ch_nfe, tp_evento)

    monkeypatch.setattr("src.workers.SefazClient", FakeSefazClient)
    monkeypatch.setattr("src.workers.time.sleep", lambda _s: None)

    worker = DownloadWorker(
        certificado=cert,
        storage=storage,
        output_dir=tmp_path / "out",
        uf="SP",
        ambiente=1,
        baixar_nfe=True,
        baixar_cte=False,
        auto_manifestar=True,
    )
    summaries: list[dict] = []
    worker.finished_summary.connect(summaries.append)
    worker.run()

    assert len(dist_calls) == 2  # 1o distNSU (resumos) + 2o distNSU (XMLs completos em lote)
    assert all(c["ch_nfe"] is None for c in dist_calls)
    assert summaries[0]["Manifestacoes"] == 7
    assert summaries[0]["NFe_Entrada"] == 7
    assert storage.get_remaining_cooldown_seconds(EMPRESA_CNPJ, 1, "nfe") > 3000


def test_portal_zip_capture_and_saida_event_keys(tmp_path: Path) -> None:
    """Valida extração de chaves de saída de Eventos e captura de .xml/.zip do portal."""
    import io
    import zipfile

    storage = FiscalStorage(tmp_path / "portal.db")
    pfx = _create_test_pfx(tmp_path, "1234")
    cert = carregar_certificado_pfx(pfx, "1234")

    certs_pw = build_client_certificates_for_playwright(cert)
    assert len(certs_pw) == len(PORTAL_ORIGINS)
    assert b"BEGIN CERTIFICATE" in certs_pw[0]["cert"]
    assert b"BEGIN PRIVATE KEY" in certs_pw[0]["key"]

    # Insere 2 eventos de chaves de saída da empresa (2610 NF 23477 e 2611 NF 24296)
    ch_out_10 = CHAVE_NFE_SAIDA  # 2610, NF 23477
    ch_out_11 = "35261107797579000376550000000242961125126001"
    for ch, dh in ((ch_out_10, "2026-10-05T10:00:00-03:00"), (ch_out_11, "2026-11-02T10:00:00-03:00")):
        ev_xml = (
            f'<procEventoNFe versao="1.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
            f'<evento versao="1.00"><infEvento Id="ID210210{ch}01">'
            f"<CNPJ>{FORNECEDOR_CNPJ}</CNPJ><chNFe>{ch}</chNFe>"
            f"<dhEvento>{dh}</dhEvento><tpEvento>210210</tpEvento><nSeqEvento>1</nSeqEvento>"
            f"</infEvento></evento></procEventoNFe>"
        ).encode("utf-8")
        p_ev = parse_xml_document(ev_xml, empresa_cnpj=EMPRESA_CNPJ)
        storage.upsert_documento(p_ev, tmp_path / f"{ch}_ev.xml", EMPRESA_CNPJ, 1, xml_bytes=ev_xml)

    todas = storage.list_chaves_saida_eventos(EMPRESA_CNPJ)
    assert [x["chave"] for x in todas] == [ch_out_10, ch_out_11]
    so_nov = storage.list_chaves_saida_eventos(EMPRESA_CNPJ, competencias={"2026-11"}, min_nnf=24000)
    assert [x["chave"] for x in so_nov] == [ch_out_11]

    # Simula captura de .zip baixado do Portal SEFAZ-SP contendo o XML completo da saída de 11/2026
    xml_out_11 = _sample_nfe_xml(ch_out_11, EMPRESA_CNPJ, FORNECEDOR_CNPJ, "1", "24296").replace(
        b"2026-10-01", b"2026-11-02"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{ch_out_11}.xml", xml_out_11)

    out_dir = tmp_path / "out_portal"
    capturados = processar_arquivo_baixado_portal(
        file_bytes=buf.getvalue(),
        filename="lote_sefaz_sp.zip",
        storage=storage,
        output_dir=out_dir,
        empresa_cnpj=EMPRESA_CNPJ,
        ambiente=1,
        estrutura_pastas="tipo_mes",
    )
    assert len(capturados) == 1
    assert capturados[0].categoria == "NFe_Saida"
    assert (out_dir / EMPRESA_CNPJ / "NFe_Saida" / "2026-11" / f"{ch_out_11}.xml").is_file()

    # Após capturar o XML completo, ela sai da lista de pendentes!
    pendentes_nov = storage.list_chaves_saida_eventos(EMPRESA_CNPJ, competencias={"2026-11"})
    assert pendentes_nov == []

    # Testa varredura de diretório temporário de download (ignora .crdownload e evita duplicidade)
    dl_tmp = tmp_path / "dl_tmp"
    dl_tmp.mkdir()
    (dl_tmp / "parcial.xml.crdownload").write_bytes(b"<nfeProc/>")
    xml_out_10 = _sample_nfe_xml(ch_out_10, EMPRESA_CNPJ, FORNECEDOR_CNPJ, "1", "23477")
    (dl_tmp / f"{ch_out_10}-nfe.xml").write_bytes(xml_out_10)
    seen: set[str] = set()
    first_scan = ingest_portal_directory(dl_tmp, seen, storage, out_dir, EMPRESA_CNPJ)
    assert len(first_scan) == 1
    assert first_scan[0][1].chave == ch_out_10
    assert (out_dir / EMPRESA_CNPJ / "NFe_Saida" / "2026-10" / f"{ch_out_10}.xml").is_file()
    second_scan = ingest_portal_directory(dl_tmp, seen, storage, out_dir, EMPRESA_CNPJ)
    assert second_scan == []


def test_nfce_propria_vira_nfce_saida():
    xml = _sample_nfe_xml(NFCE_SP, EMPRESA_CNPJ, "", "1", "123").replace(b"<mod>55</mod>", b"<mod>65</mod>")
    p = parse_xml_document(xml, empresa_cnpj=EMPRESA_CNPJ)
    assert (p.categoria, p.modelo, p.tipo_doc, p.chave) == ("NFCe_Saida", "65", "NFe", NFCE_SP)


def test_nfe55_propria_continua_nfe_saida():
    p = parse_xml_document(_sample_nfe_xml(CHAVE_NFE_SAIDA, EMPRESA_CNPJ, FORNECEDOR_CNPJ, "1", "23477"), EMPRESA_CNPJ)
    assert p.categoria == "NFe_Saida"


def test_chave_alfanumerica_e_preservada():
    xml = _sample_nfe_xml(NFCE_ALFA, EMPRESA_CNPJ, "", "1", "123")
    assert parse_xml_document(xml, EMPRESA_CNPJ).chave == NFCE_ALFA
