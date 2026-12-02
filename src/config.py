"""Configurações, URLs oficiais SEFAZ e mapeamentos de UF/Eventos."""

from pathlib import Path

APP_NAME = "RPA Fiscal XML Downloader (NF-e & CT-e)"
APP_VERSION = "1.0.0"

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"
DEFAULT_OUTPUT_DIR = BASE_DIR / "downloads_xml"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "fiscal_downloader.db"

# Ambiente SEFAZ
AMBIENTE_PRODUCAO = 1
AMBIENTE_HOMOLOGACAO = 2

# Namespaces oficiais
NS_NFE = "http://www.portalfiscal.inf.br/nfe"
NS_CTE = "http://www.portalfiscal.inf.br/cte"
NS_SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
NS_WSDL_NFE_DIST = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"
NS_WSDL_CTE_DIST = "http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe"
NS_WSDL_NFE_EVENTO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4"
NS_WSDL_NFE_CONSULTA = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4"

# Endpoints Ambiente Nacional (AN)
SEFAZ_ENDPOINTS = {
    AMBIENTE_PRODUCAO: {
        "nfe_dist": "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
        "cte_dist": "https://www1.cte.fazenda.gov.br/CTeDistribuicaoDFe/CTeDistribuicaoDFe.asmx",
        "nfe_evento": "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
    },
    AMBIENTE_HOMOLOGACAO: {
        "nfe_dist": "https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
        "cte_dist": "https://hom1.cte.fazenda.gov.br/CTeDistribuicaoDFe/CTeDistribuicaoDFe.asmx",
        "nfe_evento": "https://hom1.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
    },
}

# Consulta Protocolo NF-e 4.00 por UF
NFE_CONSULTA_PROTOCOLO_URLS = {
    AMBIENTE_PRODUCAO: {
        "AM": "https://nfe.sefaz.am.gov.br/services2/services/NfeConsulta4",
        "BA": "https://nfe.sefaz.ba.gov.br/webservices/NFeConsultaProtocolo4/NFeConsultaProtocolo4.asmx",
        "GO": "https://nfe.sefaz.go.gov.br/nfe/services/NFeConsultaProtocolo4",
        "MA": "https://www.sefazvirtual.fazenda.gov.br/NFeConsultaProtocolo4/NFeConsultaProtocolo4.asmx",
        "MG": "https://nfe.fazenda.mg.gov.br/nfe2/services/NFeConsultaProtocolo4",
        "MS": "https://nfe.sefaz.ms.gov.br/ws/NFeConsultaProtocolo4",
        "MT": "https://nfe.sefaz.mt.gov.br/nfews/v2/services/NfeConsulta4",
        "PE": "https://nfe.sefaz.pe.gov.br/nfe-service/services/NFeConsultaProtocolo4",
        "PR": "https://nfe.sefa.pr.gov.br/nfe/NFeConsultaProtocolo4",
        "RS": "https://nfe.sefazrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
        "SP": "https://nfe.fazenda.sp.gov.br/ws/nfeconsultaprotocolo4.asmx",
        "SVRS": "https://nfe.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
    },
    AMBIENTE_HOMOLOGACAO: {
        "AM": "https://homnfe.sefaz.am.gov.br/services2/services/NfeConsulta4",
        "BA": "https://hnfe.sefaz.ba.gov.br/webservices/NFeConsultaProtocolo4/NFeConsultaProtocolo4.asmx",
        "GO": "https://homolog.sefaz.go.gov.br/nfe/services/NFeConsultaProtocolo4",
        "MA": "https://hom.sefazvirtual.fazenda.gov.br/NFeConsultaProtocolo4/NFeConsultaProtocolo4.asmx",
        "MG": "https://hnfe.fazenda.mg.gov.br/nfe2/services/NFeConsultaProtocolo4",
        "MS": "https://hom.nfe.sefaz.ms.gov.br/ws/NFeConsultaProtocolo4",
        "MT": "https://homologacao.sefaz.mt.gov.br/nfews/v2/services/NfeConsulta4",
        "PE": "https://nfehomolog.sefaz.pe.gov.br/nfe-service/services/NFeConsultaProtocolo4",
        "PR": "https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeConsultaProtocolo4",
        "RS": "https://nfe-homologacao.sefazrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
        "SP": "https://homologacao.nfe.fazenda.sp.gov.br/ws/nfeconsultaprotocolo4.asmx",
        "SVRS": "https://nfe-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
    },
}

UF_TO_CODE = {
    "RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17",
    "MA": "21", "PI": "22", "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27",
    "SE": "28", "BA": "29", "MG": "31", "ES": "32", "RJ": "33", "SP": "35", "PR": "41",
    "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53",
}
CODE_TO_UF = {v: k for k, v in UF_TO_CODE.items()}

# Eventos de Manifestação do Destinatário (NF-e)
MANIFESTACAO_EVENTOS = {
    "210210": "Ciencia da Operacao",
    "210200": "Confirmacao da Operacao",
    "210220": "Desconhecimento da Operacao",
    "210240": "Operacao nao Realizada",
}

EVENTO_DESCRICOES = {
    "110110": "Carta de Correcao",
    "110111": "Cancelamento",
    "110112": "Cancelamento por Substituicao",
    "210200": "Confirmacao da Operacao",
    "210210": "Ciencia da Operacao",
    "210220": "Desconhecimento da Operacao",
    "210240": "Operacao nao Realizada",
}

# Portais web para consulta assistida pelo usuário (CAPTCHA resolvido manualmente em navegador visível)
PORTAL_NFE_URL = "https://www.nfe.fazenda.gov.br/portal/consultaRecaptcha.aspx?tipoConsulta=resumo&tipoConteudo=7PhJ+gAVw2g="
PORTAL_SEFAZ_SP_CONSULTA = "https://www.nfe.fazenda.sp.gov.br/ConsultaNFe/consulta/publica/ConsultarNFe.aspx"
PORTAL_SEFAZ_SP_HOME = "https://www.nfe.fazenda.sp.gov.br/ConsultaNFe/"


def get_consulta_protocolo_url(uf_or_code: str, ambiente: int = AMBIENTE_PRODUCAO) -> str:
    """Retorna a URL de NFeConsultaProtocolo4 para a UF informada (sigla ou código IBGE)."""
    uf = CODE_TO_UF.get(uf_or_code, uf_or_code).upper()
    env_urls = NFE_CONSULTA_PROTOCOLO_URLS[ambiente]
    return env_urls.get(uf, env_urls["SVRS"])


# --- SAE-NFC-e (SEFAZ-SP): listagem de chaves e download de XML ---
SAE_ENDPOINTS: dict[int, dict[str, str]] = {
    AMBIENTE_PRODUCAO: {
        "listagem": "https://nfce.fazenda.sp.gov.br/ws/NFCeListagemChaves.asmx",
        "download": "https://nfce.fazenda.sp.gov.br/ws/NFCeDownloadXML.asmx",
    },
    AMBIENTE_HOMOLOGACAO: {
        "listagem": "https://homologacao.nfce.fazenda.sp.gov.br/ws/NFCeListagemChaves.asmx",
        "download": "https://homologacao.nfce.fazenda.sp.gov.br/ws/NFCeDownloadXML.asmx",
    },
}
NS_WSDL_SAE_LISTAGEM = "http://www.portalfiscal.inf.br/nfe/wsdl/NFCeListagemChaves"
NS_WSDL_SAE_DOWNLOAD = "http://www.portalfiscal.inf.br/nfe/wsdl/NFCeDownloadXML"
SAE_ACTION_LISTAGEM = f"{NS_WSDL_SAE_LISTAGEM}/nfceListagemChaves"
SAE_ACTION_DOWNLOAD = f"{NS_WSDL_SAE_DOWNLOAD}/nfceDownloadXML"
SAE_VERSAO = "1.00"
SAE_MAX_DIAS = 99
SAE_SOBREPOSICAO_DIAS = 3
SAE_INTERVALO_INICIAL_SEG = 2.0
SAE_INTERVALO_TETO_SEG = 10.0
SAE_RECUO_MINUTOS = (5, 10, 20, 40, 60)
SAE_MAX_656_SEGUIDOS = 3
SAE_TENTATIVAS_REDE = 3
SAE_MAX_FALHAS_COMUNICACAO_SEGUIDAS = 3
