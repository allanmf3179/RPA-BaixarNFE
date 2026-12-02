# Fila persistente e NFC-e via SAE (SEFAZ-SP) — Plano de Implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Baixar automaticamente as NFC-e (modelo 65) de emissão própria das empresas de SP cadastradas, pelos webservices SAE-NFC-e da SEFAZ-SP, com fila persistente no SQLite e recuo automático em `cStat 656`.

**Architecture:** Módulos pequenos e independentes: `chaves.py` (chave de acesso), `sae_client.py` (SOAP), `sae_montagem.py` (resposta para `nfeProc`), `sae_triagem.py` (triagem de chaves coladas), `nfce_sae_worker.py` (QThread que lista e baixa), `ui/fila_widget.py` (tela). A fila e o estado ficam no SQLite existente. O que já existe para gravar XML e catálogo é reaproveitado.

**Tech Stack:** Python 3.13, PySide6, SQLite, `requests` com mTLS, `lxml`, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-02-fila-nfce-sae-design.md`

## Global Constraints

- Sem dependência nova em `requirements.txt`.
- Chave de acesso: `[0-9]{6}[A-Z0-9]{12}[0-9]{26}` (44 posições, CNPJ alfanumérico). Nunca `\d{44}` em código novo.
- Fuso de Brasília com deslocamento fixo de -3 horas (`timezone(timedelta(hours=-3))`), sem `zoneinfo`.
- Datas enviadas ao SAE no formato `AAAA-MM-DDThh:mm`, atributo `versao="1.00"`, namespace `http://www.portalfiscal.inf.br/nfe`.
- Limite de histórico: 99 dias. Sobreposição da listagem: 3 dias.
- Intervalo entre chamadas: 2,0 s de início, multiplicado por 1,5 a cada `656`, teto de 10 s.
- Recuo do `656`: 5, 10, 20, 40, 60 minutos, **global** (não por empresa). Três `656` seguidos encerram a execução.
- Status da fila: `pendente`, `baixado`, `fora_prazo`, `erro`. Rota desta etapa: `sae`. Origens: `listagem`, `colado`, `arquivo`.
- Categoria nova: `NFCe_Saida`.
- Nunca automatizar resolução de CAPTCHA. Nenhum teste automatizado usa rede.
- Textos de tela, registro e comentários em português, como no restante do projeto.
- Comando de teste: `python -m pytest -q`. Se der `PermissionError` na pasta temporária, acrescentar `-p no:cacheprovider --basetemp=<pasta temporária gravável>`. Linha de base antes de começar: 9 testes passando.
- Commits: só se a pasta for repositório git (ver Task 0). Se não for, pular os passos de commit.

## Review Focus

Entradas e falhas que a especificação implica e que precisam de teste próprio:

1. **Resposta que não é XML do SAE** (página HTML de erro 403, SOAP Fault): o cliente levanta `SefazClientError` com mensagem legível; o worker trata como falha de rede. Teste na Task 4.
2. **`cStat 200` sem `NFe` na resposta** (grupo `proc` ausente ou só com eventos): a chave vai para `erro` com detalhe "resposta sem NFe" e a execução continua. Teste na Task 8.
3. **Falha ao gravar uma nota** (exceção em montagem, leitura ou disco): só aquela chave vai para `erro`; as seguintes são processadas. Teste na Task 8.
4. **Parada pedida durante a espera do `656`**: a execução termina logo, `sae_cooldown_ate` fica gravado e a chave continua `pendente`. Teste na Task 8.
5. **Certificado vencido** numa das empresas: a empresa é pulada com aviso, sem chamada à SEFAZ, e as outras seguem. Teste na Task 7.

## Estrutura de arquivos

| Arquivo | Ação | Responsabilidade |
|---|---|---|
| `src/chaves.py` | criar | Extrair, validar e decodificar chaves de acesso |
| `src/storage.py` | alterar | Tabela `fila_download` e métodos da fila |
| `src/xml_processor.py` | alterar | Categoria `NFCe_Saida`; chave alfanumérica |
| `src/workers.py` | alterar | `NFCe_Saida` no resumo do `DownloadWorker` |
| `src/config.py` | alterar | Endereços, namespaces, ações e limites do SAE |
| `src/sefaz_client.py` | alterar | `post_soap12` como função de módulo |
| `src/sae_client.py` | criar | Requisições e respostas dos dois webservices |
| `src/sae_montagem.py` | criar | `nfeProc` e `procEventoNFe` a partir da resposta |
| `src/sae_triagem.py` | criar | Triagem de chaves coladas para a rota `sae` |
| `src/nfce_sae_worker.py` | criar | Worker de listagem e download |
| `src/ui/fila_widget.py` | criar | Grupo "Fila de Download" da aba 4 |
| `src/ui/main_window.py` | alterar | Caixa da aba 1, encadeamento dos workers, inclusão do widget |
| `src/organizer.py` | alterar | Importação de `.txt`/`.csv` usa `chaves.extrair_chaves` |
| `tools/sae_wsdl.py` | criar | Baixa os WSDLs com um A1 cadastrado |
| `tests/fixtures/sae_xsd/*.xsd` | criar | Os 4 XSDs oficiais do SAE |
| `tests/test_chaves.py`, `test_fila.py`, `test_sae_client.py`, `test_sae_montagem.py`, `test_sae_triagem.py`, `test_nfce_sae_worker.py`, `test_fila_widget.py` | criar | Um arquivo de teste por unidade |
| `README.md` | alterar | Seção sobre NFC-e via SAE |

Chaves de teste, com dígito verificador já calculado, para usar em todos os testes:

```python
CNPJ_EMPRESA = "07797579000376"
NFCE_SP = "35261007797579000376650010000001231000001237"
NFCE_SP_2 = "35261107797579000376650010000001241000001246"
NFCE_ALFA = "35261012ABC34501DE35650010000001231000001234"
NFE55_SP = "35261007797579000376550010000001231000001234"
NFCE_RJ = "33261007797579000376650010000001231000001232"
NFCE_OUTRO_CNPJ = "35261011222333000181650010000001231000001233"
NFCE_DV_ERRADO = "35261007797579000376650010000001231000001238"
```

---

### Task 0: Preparação

**Files:**
- Create: `.gitignore` (só se o usuário autorizar o `git init`)
- Create: `tests/fixtures/sae_xsd/nfceListagemChaves_100.xsd`, `retNfceListagemChaves_100.xsd`, `nfceDownloadXML_100.xsd`, `retNfceDownloadXML_100.xsd`

- [ ] **Step 1: Confirmar a linha de base**

Run: `python -m pytest -q`
Expected: `9 passed`

- [ ] **Step 2: Perguntar ao usuário se quer `git init`**

A pasta não é repositório git. Se o usuário autorizar, criar `.gitignore` **antes** do primeiro `git add`, com: `data/`, `downloads_xml/`, `Xmls/`, `Arquivos/`, `tmp*/`, `debug.log`, `__pycache__/`, `.pytest_cache/`, `*.pfx`, `*.p12`. A pasta `data/` contém o SQLite com os certificados dos clientes; nunca pode entrar no repositório. Se o usuário não autorizar, seguir sem commits.

- [ ] **Step 3: Baixar os XSDs oficiais**

Baixar `https://portal.fazenda.sp.gov.br/servicos/nfce/Documents/xsd_nfceListagemChaves_nfceDownloadXML.zip` para uma pasta vazia fora do projeto, extrair, e copiar os 4 arquivos `.xsd` para `tests/fixtures/sae_xsd/` sem alterar o conteúdo.

- [ ] **Step 4: Commit** (se houver git)

```bash
git add .gitignore tests/fixtures/sae_xsd docs
git commit -m "chore: prepara repositório e XSDs do SAE-NFC-e"
```

---

### Task 1: Chaves de acesso

**Files:**
- Create: `src/chaves.py`
- Test: `tests/test_chaves.py`

**Interfaces:**
- Produces:
  - `RE_CHAVE: re.Pattern` — `(?<![0-9A-Z])\d{6}[0-9A-Z]{12}\d{26}(?![0-9A-Z])`
  - `extrair_chaves(texto: str) -> list[str]` — sem repetição, na ordem de aparição
  - `validar_dv(chave: str) -> bool`
  - `@dataclass ChaveInfo(c_uf: str, aamm: str, cnpj: str, modelo: str, serie: int, numero: int)`
  - `decodificar(chave: str) -> ChaveInfo` — levanta `ValueError` se a chave não casar com `RE_CHAVE`

- [ ] **Step 1: Escrever os testes**

```python
def test_extrai_chaves_de_texto_com_ruido():
    texto = f"NFe{NFCE_SP} lixo 123 {NFCE_ALFA};{NFCE_SP}\n|C100|0|1|{NFE55_SP}|"
    assert extrair_chaves(texto) == [NFCE_SP, NFCE_ALFA, NFE55_SP]

def test_nao_extrai_sequencia_maior_que_44():
    assert extrair_chaves("9" + NFCE_SP) == []
    assert extrair_chaves(NFCE_SP + "9") == []

def test_nao_extrai_letras_minusculas():
    assert extrair_chaves(NFCE_ALFA.lower()) == []

def test_valida_dv():
    assert validar_dv(NFCE_SP) and validar_dv(NFCE_ALFA) and validar_dv(NFE55_SP)
    assert not validar_dv(NFCE_DV_ERRADO)
    assert not validar_dv("123")

def test_decodifica():
    info = decodificar(NFCE_ALFA)
    assert (info.c_uf, info.aamm, info.cnpj, info.modelo, info.serie, info.numero) == (
        "35", "2610", "12ABC34501DE35", "65", 1, 123)
    with pytest.raises(ValueError):
        decodificar("abc")
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_chaves.py -q`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.chaves'`

- [ ] **Step 3: Implementar `src/chaves.py`**

Dígito verificador: percorrer as 43 primeiras posições da direita para a esquerda com pesos 2, 3, ..., 9 e de volta a 2; valor de cada caractere é `ord(c) - 48`; `dv = 11 - (soma % 11)`; se `dv >= 10`, vale 0. Posições da chave: UF `[0:2]`, ano e mês `[2:6]`, CNPJ `[6:20]`, modelo `[20:22]`, série `[22:25]`, número `[25:34]`.

- [ ] **Step 4: Rodar e ver passar**

Run: `python -m pytest tests/test_chaves.py -q`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/chaves.py tests/test_chaves.py
git commit -m "feat: extração e validação de chaves de acesso com CNPJ alfanumérico"
```

---

### Task 2: Fila persistente no SQLite

**Files:**
- Modify: `src/storage.py` (`_init_schema`, e métodos novos depois de `list_chaves_saida_eventos`)
- Test: `tests/test_fila.py`

**Interfaces:**
- Produces, em `FiscalStorage`:
  - `enfileirar(self, chaves: Iterable[str], empresa_cnpj: str, ambiente: int, modelo: str, rota: str, origem: str) -> int` — `INSERT OR IGNORE`, status inicial `pendente`; devolve quantas linhas entraram
  - `proximas_pendentes(self, rota: str, empresa_cnpj: str, ambiente: int, limite: int = 200) -> list[str]` — ordem de `criado_em`, depois `chave`
  - `marcar_fila(self, chave: str, ambiente: int, status: str, c_stat: str = "", detalhe: str = "") -> None` — soma 1 em `tentativas`, atualiza `atualizado_em`
  - `contar_fila(self, rota: str, empresa_cnpj: str = "") -> dict[str, int]` — sempre com as 4 chaves `pendente`, `baixado`, `fora_prazo`, `erro`
  - `listar_fila(self, rota: str, empresa_cnpj: str = "", status: str = "", limite: int = 2000) -> list[dict]` — mais recentes primeiro
  - `reabrir_erros(self, rota: str, empresa_cnpj: str = "") -> int` — `erro` volta a `pendente`; devolve quantas

- [ ] **Step 1: Escrever os testes**

```python
def test_enfileirar_nao_duplica(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    assert st.enfileirar([NFCE_SP, NFCE_SP_2], CNPJ_EMPRESA, 1, "65", "sae", "listagem") == 2
    assert st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "colado") == 0
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP, NFCE_SP_2]

def test_mesma_chave_em_ambientes_diferentes(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    assert st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 2, "65", "sae", "listagem") == 1

def test_transicoes_e_contagem(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP, NFCE_SP_2, NFCE_ALFA], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    st.marcar_fila(NFCE_SP, 1, "baixado", "200", "ok")
    st.marcar_fila(NFCE_SP_2, 1, "erro", "205", "Chave não encontrada")
    assert st.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 1, "baixado": 1, "fora_prazo": 0, "erro": 1}
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_ALFA]
    linha = [l for l in st.listar_fila("sae", status="erro")][0]
    assert (linha["chave"], linha["c_stat"], linha["tentativas"]) == (NFCE_SP_2, "205", 1)

def test_reabrir_erros(tmp_path):
    st = FiscalStorage(tmp_path / "f.db")
    st.enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    st.marcar_fila(NFCE_SP, 1, "erro", "205", "x")
    assert st.reabrir_erros("sae", CNPJ_EMPRESA) == 1
    assert st.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP]

def test_fila_sobrevive_a_reabertura(tmp_path):
    FiscalStorage(tmp_path / "f.db").enfileirar([NFCE_SP], CNPJ_EMPRESA, 1, "65", "sae", "listagem")
    assert FiscalStorage(tmp_path / "f.db").contar_fila("sae")["pendente"] == 1
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_fila.py -q`
Expected: FAIL com `AttributeError: 'FiscalStorage' object has no attribute 'enfileirar'`

- [ ] **Step 3: Implementar**

Acrescentar ao `executescript` de `_init_schema` o `CREATE TABLE fila_download` e o índice `idx_fila_status`, exatamente como na seção 5.4 da especificação. Implementar os 6 métodos com as assinaturas acima. O estado do SAE (`sae_cursor:<cnpj>:<ambiente>`, `sae_cooldown_ate`, `sae_recuo_min`, `sae_intervalo_seg`) usa `get_config`/`set_config`, que já existem; nada a criar para ele.

- [ ] **Step 4: Rodar e ver passar**

Run: `python -m pytest tests/test_fila.py -q`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/storage.py tests/test_fila.py
git commit -m "feat: fila persistente de download no SQLite"
```

---

### Task 3: Categoria `NFCe_Saida` e chave alfanumérica no leitor de XML

**Files:**
- Modify: `src/xml_processor.py:22` (comentário), `:118-123` (chave de evento), `:231-233` (chave de NF-e), `:256-264` (categoria), `:320` (docstring)
- Modify: `src/workers.py:93-102` (resumo do `DownloadWorker`)
- Modify: `src/ui/main_window.py:512` (filtro), `:1206-1212` (mensagem final), `:1242` (indicador de saída), `:1271` (cor)
- Test: `tests/test_core.py` (acrescentar ao final)

**Interfaces:**
- Consumes: `chaves.RE_CHAVE` (Task 1)
- Produces: `parse_xml_document` devolve `categoria == "NFCe_Saida"` para NF-e de modelo 65 emitida pela empresa com `tpNF == "1"`, e `chave` com letras preservadas

- [ ] **Step 1: Escrever os testes** (em `tests/test_core.py`)

```python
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
```

Definir `NFCE_SP` e `NFCE_ALFA` no topo do arquivo com os valores do quadro de chaves de teste.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_core.py -q -k "nfce or alfanumerica"`
Expected: FAIL — `'NFe_Saida' != 'NFCe_Saida'` e chave alfanumérica truncada

- [ ] **Step 3: Implementar**

Em `xml_processor.py`, criar `_extrair_chave(texto: str) -> str` que devolve a primeira ocorrência de `RE_CHAVE` em `texto` ou, se não houver, `_only_digits(texto)` (comportamento antigo). Usar no lugar de `_only_digits` para a chave nos ramos de evento e de NF-e. Na classificação: quando o resultado seria `NFe_Saida` e `modelo == "65"`, usar `NFCe_Saida` (nos dois ramos, com e sem CNPJ da empresa).

Em `workers.py`, acrescentar `"NFCe_Saida": 0` ao resumo. Em `main_window.py`: incluir `"NFCe_Saida"` na lista do filtro depois de `"NFe_Saida"`; acrescentar `NFC-e Saída: {summary.get('NFCe_Saida', 0)}` à mensagem final; o indicador de saída passa a somar quantidade e total de `NFe_Saida` e `NFCe_Saida`; a cor de `NFCe_Saida` é a mesma de `NFe_Saida`. Não mexer em `organizer.py:106`.

- [ ] **Step 4: Rodar tudo**

Run: `python -m pytest -q`
Expected: todos passando (9 anteriores, mais os das Tasks 1 e 2, mais 3 novos)

- [ ] **Step 5: Commit**

```bash
git add src/xml_processor.py src/workers.py src/ui/main_window.py tests/test_core.py
git commit -m "feat: categoria NFCe_Saida e leitura de chave alfanumérica"
```

---

### Task 4: Cliente SOAP do SAE

**Files:**
- Modify: `src/config.py` (constantes novas ao final)
- Modify: `src/sefaz_client.py:418-440` (`_post_soap12`)
- Create: `src/sae_client.py`, `tools/sae_wsdl.py`
- Test: `tests/test_sae_client.py`

**Interfaces:**
- Produces, em `config.py`:
  - `SAE_ENDPOINTS: dict[int, dict[str, str]]` — chaves `"listagem"` e `"download"`, para os ambientes 1 e 2, com os endereços da seção 4 da especificação
  - `NS_WSDL_SAE_LISTAGEM = "http://www.portalfiscal.inf.br/nfe/wsdl/NFCeListagemChaves"`, `NS_WSDL_SAE_DOWNLOAD = "http://www.portalfiscal.inf.br/nfe/wsdl/NFCeDownloadXML"`
  - `SAE_ACTION_LISTAGEM = f"{NS_WSDL_SAE_LISTAGEM}/nfceListagemChaves"`, `SAE_ACTION_DOWNLOAD = f"{NS_WSDL_SAE_DOWNLOAD}/nfceDownloadXML"`
  - `SAE_VERSAO = "1.00"`, `SAE_MAX_DIAS = 99`, `SAE_SOBREPOSICAO_DIAS = 3`, `SAE_INTERVALO_INICIAL_SEG = 2.0`, `SAE_INTERVALO_TETO_SEG = 10.0`, `SAE_RECUO_MINUTOS = (5, 10, 20, 40, 60)`, `SAE_MAX_656_SEGUIDOS = 3`, `SAE_TENTATIVAS_REDE = 3`
- Produces, em `sefaz_client.py`: `post_soap12(certificado: CertificadoA1, url: str, soap_action: str, payload: bytes, timeout: int = 35) -> bytes`; `SefazClient._post_soap12` passa a chamá-la
- Produces, em `sae_client.py`:
  - `@dataclass ListagemResponse(c_stat: str, x_motivo: str, chaves: list[str], dh_emis_ult_nfce: str, raw_xml: str)`
  - `@dataclass SaeEvento(dh_inc: str, n_prot: str, evento_xml: bytes)`
  - `@dataclass DownloadResponse(c_stat: str, x_motivo: str, tp_amb: str, ver_aplic: str, nfe_xml: bytes | None, n_prot: str, dh_inc: str, eventos: list[SaeEvento], raw_xml: str)`
  - `build_listagem_soap(tp_amb: int, dh_inicial: str, dh_final: str | None = None) -> bytes`
  - `build_download_soap(tp_amb: int, chave: str) -> bytes`
  - `parse_listagem_response(xml: bytes | str) -> ListagemResponse`
  - `parse_download_response(xml: bytes | str) -> DownloadResponse`
  - `class SaeClient: __init__(self, certificado, timeout: int = 35)`, `listar_chaves(self, ambiente: int, dh_inicial: str, dh_final: str | None = None) -> ListagemResponse`, `baixar_xml(self, ambiente: int, chave: str) -> DownloadResponse`
  - Erros de transporte, SOAP Fault e resposta que não é XML levantam `SefazClientError` (importada de `sefaz_client`)

- [ ] **Step 1 (com o usuário): obter os WSDLs**

Criar `tools/sae_wsdl.py`: recebe `<CNPJ>` e `--ambiente` (padrão 2), carrega o certificado com `FiscalStorage().load_empresa_certificado(cnpj)` (se a senha não estiver salva, pede com `getpass`), faz `GET <endereço>?wsdl` com mTLS para os dois serviços, grava em `docs/referencias/sae/NFCeListagemChaves.wsdl` e `NFCeDownloadXML.wsdl`, e imprime `targetNamespace`, nomes das operações e `soapAction`. O script usa o certificado real de um cliente contra a SEFAZ: **só o usuário roda**, ou autoriza a rodar. Se os valores impressos diferirem das constantes acima, corrigir as constantes e o nome do elemento que envolve a mensagem (padrão: `nfeDadosMsg`). Se o usuário não puder rodar agora, seguir com os valores padrão e deixar a conferência para a Task 11.

- [ ] **Step 2: Escrever os testes**

```python
XSD_DIR = Path(__file__).parent / "fixtures" / "sae_xsd"

def _valida(xsd_nome: str, envelope: bytes, raiz: str) -> None:
    schema = etree.XMLSchema(etree.parse(str(XSD_DIR / xsd_nome)))
    no = etree.fromstring(envelope).xpath(f"//*[local-name()='{raiz}']")[0]
    schema.assertValid(etree.fromstring(etree.tostring(no)))

def test_requisicao_listagem_valida_no_xsd():
    _valida("nfceListagemChaves_100.xsd", build_listagem_soap(1, "2026-10-01T00:00"), "nfceListagemChaves")
    _valida("nfceListagemChaves_100.xsd", build_listagem_soap(2, "2026-10-01T00:00", "2026-10-31T23:59"), "nfceListagemChaves")

def test_requisicao_download_valida_no_xsd():
    _valida("nfceDownloadXML_100.xsd", build_download_soap(1, NFCE_ALFA), "nfceDownloadXML")

def test_le_listagem_completa_incompleta_e_vazia():
    r = parse_listagem_response(_ret_listagem("100", "Consulta realizada com sucesso", [NFCE_SP, NFCE_SP_2]))
    assert (r.c_stat, r.chaves, r.dh_emis_ult_nfce) == ("100", [NFCE_SP, NFCE_SP_2], "")
    r = parse_listagem_response(_ret_listagem("101", "lista incompleta", [NFCE_SP], ult="2026-10-20T23:59:10"))
    assert (r.c_stat, r.dh_emis_ult_nfce) == ("101", "2026-10-20T23:59:10")
    assert parse_listagem_response(_ret_listagem("107", "sem registros", [])).chaves == []

def test_le_download_com_nfe_e_evento():
    r = parse_download_response(_ret_download("200", nfe=True, eventos=1))
    assert r.c_stat == "200" and r.n_prot == "135260000001234" and r.dh_inc == "2026-10-01T10:00:00-03:00"
    assert r.nfe_xml.startswith(b"<NFe") and len(r.eventos) == 1
    assert b"soap" not in r.nfe_xml and b"XMLSchema" not in r.nfe_xml

def test_le_download_rejeitado_e_sem_nfe():
    assert parse_download_response(_ret_download("207", nfe=False, eventos=0)).nfe_xml is None
    assert parse_download_response(_ret_download("200", nfe=False, eventos=1)).nfe_xml is None

def test_resposta_que_nao_e_do_sae_levanta_erro():
    for corpo in (b"<html><body>403 Forbidden</body></html>", b"nao e xml", _soap_fault("Acesso negado")):
        with pytest.raises(SefazClientError):
            parse_download_response(corpo)
        with pytest.raises(SefazClientError):
            parse_listagem_response(corpo)
```

Os auxiliares `_ret_listagem`, `_ret_download` e `_soap_fault` montam a resposta **dentro de um envelope SOAP 1.2 com `xmlns:xsi`, `xmlns:xsd` e `xmlns:soap12` declarados na raiz**, seguindo os XSDs `retNfce*`. Isso é necessário para o teste dos namespaces.

- [ ] **Step 3: Rodar e ver falhar**

Run: `python -m pytest tests/test_sae_client.py -q`
Expected: FAIL com `ModuleNotFoundError: No module named 'src.sae_client'`

- [ ] **Step 4: Implementar**

Envelope no mesmo formato de `build_consulta_protocolo_soap` em `sefaz_client.py`. Em `parse_download_response`, cada elemento extraído (`NFe` e cada `evento`) passa por `copy.deepcopy` seguido de `etree.cleanup_namespaces` antes de `etree.tostring`. Sem isso o `lxml` copia para o elemento os namespaces do envelope SOAP, e a assinatura do emitente, que usa canonicalização inclusiva, deixa de conferir.

- [ ] **Step 5: Rodar e ver passar**

Run: `python -m pytest -q`
Expected: todos passando, incluindo os 6 novos e o teste antigo `test_soap_builders_and_xmldsig_signature`

- [ ] **Step 6: Commit**

```bash
git add src/config.py src/sefaz_client.py src/sae_client.py tools/sae_wsdl.py tests/test_sae_client.py docs/referencias
git commit -m "feat: cliente SOAP dos webservices SAE-NFC-e"
```

---

### Task 5: Montagem do `nfeProc` e do evento

**Files:**
- Create: `src/sae_montagem.py`
- Test: `tests/test_sae_montagem.py`

**Interfaces:**
- Consumes: `DownloadResponse`, `SaeEvento` (Task 4)
- Produces:
  - `montar_nfe_proc(resp: DownloadResponse, chave: str) -> bytes` — levanta `ValueError("resposta sem NFe")` se `resp.nfe_xml is None`
  - `montar_proc_evento(evento: SaeEvento, tp_amb: str, ver_aplic: str) -> bytes`

- [ ] **Step 1: Escrever os testes**

```python
def test_nfe_proc_montado():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    doc = etree.fromstring(montar_nfe_proc(resp, NFCE_SP))
    assert etree.QName(doc).localname == "nfeProc" and doc.get("versao") == "4.00"
    assert [etree.QName(f).localname for f in doc] == ["NFe", "protNFe"]
    inf = doc.xpath("//*[local-name()='infProt']")[0]
    assert [etree.QName(f).localname for f in inf] == [
        "tpAmb", "verAplic", "chNFe", "dhRecbto", "nProt", "digVal", "cStat", "xMotivo"]
    valor = {etree.QName(f).localname: f.text for f in inf}
    assert valor["chNFe"] == NFCE_SP and valor["nProt"] == "135260000001234"
    assert valor["dhRecbto"] == "2026-10-01T10:00:00-03:00"
    assert valor["digVal"] == "ZGlnZXN0b2RldGVzdGU=" and valor["cStat"] == "100"
    assert valor["xMotivo"] == "Autorizado o uso da NF-e"

def test_nfe_original_nao_muda():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    nfe = etree.fromstring(montar_nfe_proc(resp, NFCE_SP))[0]
    copia = copy.deepcopy(nfe); etree.cleanup_namespaces(copia)
    assert etree.tostring(copia) == resp.nfe_xml

def test_nfe_proc_passa_pelo_leitor():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP))
    p = parse_xml_document(montar_nfe_proc(resp, NFCE_SP), empresa_cnpj=CNPJ_EMPRESA)
    assert (p.categoria, p.chave, p.protocolo) == ("NFCe_Saida", NFCE_SP, "135260000001234")

def test_evento_montado_passa_pelo_leitor():
    resp = parse_download_response(_ret_download_assinado(NFCE_SP, eventos=1))
    xml = montar_proc_evento(resp.eventos[0], resp.tp_amb, resp.ver_aplic)
    p = parse_xml_document(xml, empresa_cnpj=CNPJ_EMPRESA)
    assert (p.tipo_doc, p.chave, p.tp_evento, p.protocolo) == ("Evento", NFCE_SP, "110111", "135260000005678")

def test_sem_nfe_levanta_erro():
    with pytest.raises(ValueError, match="resposta sem NFe"):
        montar_nfe_proc(parse_download_response(_ret_download_assinado(NFCE_SP, com_nfe=False)), NFCE_SP)
```

`_ret_download_assinado` monta uma resposta cuja `NFe` tem `<mod>65</mod>`, emitente `CNPJ_EMPRESA`, `tpNF` 1 e um bloco `Signature` com `<DigestValue>ZGlnZXN0b2RldGVzdGU=</DigestValue>`; o evento é um cancelamento (`tpEvento` 110111, `nSeqEvento` 1, `cOrgao` 35) com `nProt` `135260000005678`.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_sae_montagem.py -q`
Expected: FAIL com `ModuleNotFoundError`

- [ ] **Step 3: Implementar**

`nfeProc` e `protNFe` com `versao="4.00"`, tudo no namespace `NS_NFE`. Inserir o elemento `NFe` já lido (não remontar por texto). `digVal` vem do primeiro `DigestValue` dentro da `Signature` da `NFe`; se não houver assinatura, omitir `digVal`. `dhRecbto` recebe `resp.dh_inc`. `procEventoNFe` e `retEvento` com a mesma `versao` do elemento `evento`; `retEvento/infEvento` na ordem `tpAmb`, `verAplic`, `cOrgao`, `cStat` (135), `xMotivo` ("Evento registrado e vinculado a NF-e"), `chNFe`, `tpEvento`, `nSeqEvento`, `dhRegEvento` (o `dh_inc`), `nProt`; `cOrgao`, `chNFe`, `tpEvento` e `nSeqEvento` são copiados do `infEvento` do evento.

- [ ] **Step 4: Rodar e ver passar**

Run: `python -m pytest tests/test_sae_montagem.py -q`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/sae_montagem.py tests/test_sae_montagem.py
git commit -m "feat: monta nfeProc e procEventoNFe a partir da resposta do SAE"
```

---

### Task 6: Triagem de chaves coladas

**Files:**
- Create: `src/sae_triagem.py`
- Modify: `src/organizer.py:41-50` (ramo `.txt`/`.csv`)
- Test: `tests/test_sae_triagem.py`

**Interfaces:**
- Consumes: `extrair_chaves`, `validar_dv`, `decodificar` (Task 1); `FiscalStorage.has_full_xml` (existente)
- Produces:
  - `MOTIVO_DV = "dígito verificador inválido"`, `MOTIVO_MODELO = "modelo diferente de 65"`, `MOTIVO_UF = "UF diferente de SP"`, `MOTIVO_EMPRESA = "empresa não cadastrada"`
  - `@dataclass TriagemResult(aceitas: dict[tuple[str, int], list[str]], ja_baixadas: list[str], recusadas: dict[str, list[str]])` — `aceitas` é indexado por `(cnpj, ambiente)`
  - `triar_chaves_sae(texto: str, empresas: list[dict], storage: FiscalStorage) -> TriagemResult` — `empresas` no formato de `FiscalStorage.list_empresas(apenas_ativas=True)`

- [ ] **Step 1: Escrever os testes**

```python
def test_triagem_separa_por_motivo(tmp_path):
    st = FiscalStorage(tmp_path / "t.db")
    empresas = [{"cnpj": CNPJ_EMPRESA, "uf": "SP", "ambiente": 1}]
    texto = "\n".join([NFCE_SP, NFCE_SP_2, NFE55_SP, NFCE_RJ, NFCE_OUTRO_CNPJ, NFCE_DV_ERRADO, NFCE_SP])
    r = triar_chaves_sae(texto, empresas, st)
    assert r.aceitas == {(CNPJ_EMPRESA, 1): [NFCE_SP, NFCE_SP_2]}
    assert r.recusadas == {
        MOTIVO_MODELO: [NFE55_SP], MOTIVO_UF: [NFCE_RJ],
        MOTIVO_EMPRESA: [NFCE_OUTRO_CNPJ], MOTIVO_DV: [NFCE_DV_ERRADO]}
    assert r.ja_baixadas == []

def test_triagem_reconhece_ja_baixada(tmp_path):
    # grava NFCE_SP no catálogo via upsert_documento com tipo_doc "NFe"; depois:
    assert triar_chaves_sae(NFCE_SP, empresas, st).ja_baixadas == [NFCE_SP]

def test_importacao_txt_aceita_alfanumerica_e_sped(tmp_path):
    arq = tmp_path / "sped.txt"
    arq.write_text(f"|C100|1|0|F1|65|00|1|123|{NFCE_ALFA}|01102026|\n", encoding="utf-8")
    chaves, _ = extrair_chaves_e_numeros_planilha(arq)
    assert chaves == {NFCE_ALFA}
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_sae_triagem.py -q`
Expected: FAIL com `ModuleNotFoundError`

- [ ] **Step 3: Implementar**

Ordem das verificações por chave: dígito verificador, modelo, UF (`c_uf == "35"`), empresa cadastrada (pelo CNPJ da chave), já baixada. A primeira que falhar decide o motivo. Em `organizer.py`, trocar `re.findall(r"\b\d{44}\b", text)` por `extrair_chaves(text)` no ramo `.txt`/`.csv`; a varredura de planilhas em `_scan_df` fica como está.

- [ ] **Step 4: Rodar tudo**

Run: `python -m pytest -q`
Expected: todos passando

- [ ] **Step 5: Commit**

```bash
git add src/sae_triagem.py src/organizer.py tests/test_sae_triagem.py
git commit -m "feat: triagem de chaves coladas para a fila do SAE"
```

---

### Task 7: Worker — listagem

**Files:**
- Create: `src/nfce_sae_worker.py`
- Test: `tests/test_nfce_sae_worker.py`

**Interfaces:**
- Consumes: `SaeClient`, `ListagemResponse` (Task 4); `enfileirar` (Task 2); `EmpresaTarget` (de `workers.py`); constantes `SAE_*` (Task 4)
- Produces:
  - `TZ_BRASILIA = timezone(timedelta(hours=-3))`
  - `_agora() -> datetime` — função de módulo, substituível nos testes
  - `calcular_inicio(cursor: str, agora: datetime) -> str` — o maior entre `agora - 99 dias` e `cursor - 3 dias`; sem cursor ou com cursor ilegível, `agora - 99 dias`; formato `AAAA-MM-DDThh:mm`
  - `class NfceSaeWorker(QThread)` com sinais `log_msg = Signal(str, str)`, `progress_info = Signal(str)`, `fila_atualizada = Signal()`, `finished_summary = Signal(dict)`
  - `__init__(self, targets: list[EmpresaTarget], storage: FiscalStorage, output_dir: str | Path, modo: str = "listar_e_baixar", estrutura_pastas: str = "tipo_mes")` — `modo` é `"listar_e_baixar"` ou `"so_baixar"`
  - `request_stop(self) -> None`, `run(self) -> None`
  - Chaves do resumo: `"Empresas"`, `"Listadas"`, `"Enfileiradas"`, `"NFCe_Saida"`, `"Eventos"`, `"Fora_Prazo"`, `"Erros"`

Nos testes, substituir `src.nfce_sae_worker.SaeClient` por um falso, `src.nfce_sae_worker.time.sleep` por `lambda _s: None` e `src.nfce_sae_worker._agora` por um relógio fixo em `2026-12-02T10:00` (-03:00). Chamar `worker.run()` direto, como em `test_sefaz_rate_limit_distnsu_sweep_and_656_brake`. Nesta task o falso devolve lista vazia de pendentes para baixar (a fase de download vem na Task 8; aqui ela pode ser um método vazio).

- [ ] **Step 1: Escrever os testes**

```python
def test_calcular_inicio():
    agora = datetime(2026, 12, 2, 10, 0, tzinfo=TZ_BRASILIA)
    assert calcular_inicio("", agora) == "2026-08-25T10:00"
    assert calcular_inicio("2026-11-30T08:00", agora) == "2026-11-27T08:00"
    assert calcular_inicio("2026-01-01T00:00", agora) == "2026-08-25T10:00"
    assert calcular_inicio("lixo", agora) == "2026-08-25T10:00"

def test_listagem_pagina_no_101_e_grava_cursor(...):
    # falso: 1ª chamada -> 101 com [NFCE_SP] e dhEmisUltNfce "2026-10-20T23:59:10"
    #        2ª chamada -> 100 com [NFCE_SP_2]
    assert chamadas == ["2026-08-25T10:00", "2026-10-20T23:59"]
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 2
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == "2026-12-02T10:00"
    assert resumo["Listadas"] == 2 and resumo["Enfileiradas"] == 2

def test_listagem_para_quando_data_nao_avanca(...):
    # falso: sempre 101 com dhEmisUltNfce "2026-08-25T10:00:30"
    assert len(chamadas) == 1 and resumo["Erros"] == 1
    assert storage.get_config(f"sae_cursor:{CNPJ_EMPRESA}:1") == ""

def test_listagem_nao_enfileira_o_que_ja_esta_no_catalogo(...):
    # NFCE_SP já gravada no catálogo; falso devolve [NFCE_SP, NFCE_SP_2]
    assert storage.proximas_pendentes("sae", CNPJ_EMPRESA, 1) == [NFCE_SP_2]

def test_104_refaz_uma_vez_sem_cursor(...):
    # cursor salvo "2026-11-30T08:00"; falso: 104 na 1ª, 107 na 2ª
    assert chamadas == ["2026-11-27T08:00", "2026-08-25T10:00"]

def test_empresa_fora_de_sp_e_pulada(...):
    # target com uf="RJ": nenhuma chamada ao falso; log INFO menciona "SP"

def test_certificado_vencido_e_pulado(...):
    # dois targets; o primeiro com certificado.expirado == True
    # nenhuma chamada para o primeiro; o segundo é listado; log WARN menciona "vencido"

def test_modo_so_baixar_nao_lista(...):
    # modo="so_baixar": zero chamadas a listar_chaves

def test_cooldown_ativo_encerra_sem_chamar(...):
    # sae_cooldown_ate = 2026-12-02T10:30-03:00: zero chamadas; log WARN menciona "30 min"
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_nfce_sae_worker.py -q`
Expected: FAIL com `ModuleNotFoundError`

- [ ] **Step 3: Implementar a listagem**

Regras que os testes não deixam óbvias:
- No início de `run`, se `sae_cooldown_ate` estiver no futuro, registrar aviso com os minutos restantes e encerrar (não esperar).
- Empresa com UF diferente de `SP` ou certificado vencido: pular com registro, sem contar em `Erros`.
- A cada `101`, a próxima `dataHoraInicial` é `dh_emis_ult_nfce[:16]`. Se não for maior que a usada na chamada anterior, registrar erro, somar 1 em `Erros`, não gravar cursor e ir para a fase de download.
- Com `100` ou `107`, gravar o cursor com a hora de início desta execução (não a hora do fim).
- `104`: refazer uma única vez com `calcular_inicio("", agora)`; segundo `104` é erro e pula a listagem da empresa.
- `282` e `285`: pular a empresa. `108` e `109`: encerrar a execução para todas as empresas. Qualquer outro `cStat` na listagem: erro, sem cursor, segue para o download.
- `656` e falha de rede na listagem usam o mesmo tratamento da Task 8; nesta task basta um método `_chamar(fn) -> resposta | None` com a assinatura já definida, que por ora só chama `fn`.
- Emitir `fila_atualizada` depois de cada página enfileirada.

- [ ] **Step 4: Rodar e ver passar**

Run: `python -m pytest tests/test_nfce_sae_worker.py -q`
Expected: `9 passed`

- [ ] **Step 5: Commit**

```bash
git add src/nfce_sae_worker.py tests/test_nfce_sae_worker.py
git commit -m "feat: worker do SAE com listagem paginada e cursor"
```

---

### Task 8: Worker — download, recuo do 656 e erros

**Files:**
- Modify: `src/nfce_sae_worker.py`
- Test: `tests/test_nfce_sae_worker.py` (acrescentar)

**Interfaces:**
- Consumes: `montar_nfe_proc`, `montar_proc_evento` (Task 5); `proximas_pendentes`, `marcar_fila` (Task 2); `parse_xml_document`, `save_xml_organized`, `FiscalStorage.upsert_documento` (existentes)
- Produces: `NfceSaeWorker._esperar(self, segundos: float) -> bool` — dorme em passos de no máximo 1 s chamando `time.sleep`, e devolve `False` se a parada foi pedida

- [ ] **Step 1: Escrever os testes**

```python
def test_baixa_grava_e_marca(...):
    # fila com NFCE_SP; falso devolve 200 com NFe e 1 evento
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 1
    assert storage.has_full_xml(NFCE_SP)
    doc = storage.list_documentos(empresa_cnpj=CNPJ_EMPRESA, categoria="NFCe_Saida")[0]
    assert Path(doc["arquivo_path"]).is_file() and "NFCe_Saida" in doc["arquivo_path"]
    assert (saida / CNPJ_EMPRESA / "SAE_Bruto" / "2026-10" / f"{NFCE_SP}.xml").is_file()
    assert resumo["NFCe_Saida"] == 1 and resumo["Eventos"] == 1

def test_656_espera_aumenta_intervalo_e_retoma(...):
    # falso: 656 na 1ª chamada, 200 na 2ª
    assert esperas_longas == [300]                      # 5 minutos
    assert storage.get_config("sae_intervalo_seg") == "3.0"
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["baixado"] == 1
    assert storage.get_config("sae_recuo_min") == "0" and storage.get_config("sae_cooldown_ate") == ""

def test_recuo_cresce_e_terceiro_656_encerra(...):
    # falso: sempre 656; duas chaves na fila
    assert esperas_longas == [300, 600]
    assert len(chamadas) == 3
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 2
    assert storage.get_config("sae_cooldown_ate") != ""

def test_parada_durante_espera_do_656(...):
    # falso: 656; sleep substituído chama worker.request_stop()
    assert len(chamadas) == 1
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["pendente"] == 1
    assert storage.get_config("sae_cooldown_ate") != ""

def test_207_vira_fora_prazo_e_nao_repete(...):
    assert storage.contar_fila("sae", CNPJ_EMPRESA)["fora_prazo"] == 1 and len(chamadas) == 1

def test_203_204_205_viram_erro_com_motivo(...):
    linha = storage.listar_fila("sae", status="erro")[0]
    assert (linha["c_stat"], linha["detalhe"]) == ("205", "Rejeição: Chave não encontrada")

def test_falha_de_rede_tenta_3_vezes(...):
    # falso levanta SefazClientError sempre
    assert len(chamadas) == 3 and storage.contar_fila("sae", CNPJ_EMPRESA)["erro"] == 1

def test_200_sem_nfe_vira_erro_e_segue(...):
    # fila [NFCE_SP, NFCE_SP_2]; 1ª resposta 200 sem NFe, 2ª normal
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 0, "baixado": 1, "fora_prazo": 0, "erro": 1}
    assert storage.listar_fila("sae", status="erro")[0]["detalhe"] == "resposta sem NFe"

def test_falha_ao_gravar_uma_nota_nao_para_as_outras(...):
    # save_xml_organized substituído para levantar OSError na 1ª chamada
    assert storage.contar_fila("sae", CNPJ_EMPRESA) == {"pendente": 0, "baixado": 1, "fora_prazo": 0, "erro": 1}

def test_retoma_depois_de_interrupcao(...):
    # 1ª execução: request_stop depois da 1ª chave; 2ª execução com worker novo
    # total de chamadas de download == número de chaves (nenhuma baixada duas vezes)

def test_erro_de_montagem_da_requisicao_encerra(...):
    # falso devolve 215: execução encerra, chave continua pendente, resumo["Erros"] == 1
```

`esperas_longas` é a lista dos valores passados a `_esperar` que forem maiores ou iguais a 60.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_nfce_sae_worker.py -q`
Expected: os 9 da Task 7 passam; os 11 novos falham

- [ ] **Step 3: Implementar**

Regras:
- Laço por empresa: `proximas_pendentes(..., limite=200)` repetido até vir vazio ou a parada ser pedida.
- Entre chamadas ao SAE (listagem e download), `_esperar(intervalo)`, com `intervalo` lido de `sae_intervalo_seg` (padrão `SAE_INTERVALO_INICIAL_SEG`).
- `_chamar(fn)` concentra o tratamento comum:
  - `SefazClientError`: até `SAE_TENTATIVAS_REDE` tentativas com `_esperar(intervalo)` entre elas; esgotadas, devolve `None`.
  - `656`: soma no contador de seguidos; se chegou a `SAE_MAX_656_SEGUIDOS`, grava `sae_cooldown_ate` (agora mais o próximo degrau de recuo) e sinaliza encerramento. Senão: próximo degrau de `SAE_RECUO_MINUTOS` depois do `sae_recuo_min` atual (fica em 60 no último); `intervalo = min(SAE_INTERVALO_TETO_SEG, intervalo * 1.5)`; grava `sae_recuo_min`, `sae_intervalo_seg` e `sae_cooldown_ate` (agora mais o recuo, em ISO com fuso); `_esperar(recuo * 60)`; se a espera foi interrompida, encerra **mantendo** `sae_cooldown_ate`; senão limpa `sae_cooldown_ate` e repete a mesma chamada.
  - Qualquer resposta que não seja `656`: zera o contador de seguidos; se for sucesso (`100`, `101`, `107`, `200`), grava `sae_recuo_min = "0"`.
- Por chave, depois de `_chamar`: `None` vira `erro` com detalhe "falha de rede"; `200` grava e marca `baixado`; `207` marca `fora_prazo`; `203`, `204`, `205` marcam `erro` com o `xMotivo`; `108`, `109`, `102`, `103`, `201`, `202`, `215`, `587`, `588`, `404`, `402` encerram a execução deixando a chave `pendente` e registrando `raw_xml`; qualquer outro código marca `erro` com o `xMotivo`.
- Gravação de uma nota, dentro de um `try` que cobre tudo: `montar_nfe_proc`, `parse_xml_document(xml, empresa_cnpj=cnpj, schema="sae_nfce")`, `save_xml_organized`, `upsert_documento`, depois cada evento pelo mesmo caminho com `montar_proc_evento`, depois a resposta bruta em `<saída>/<CNPJ>/SAE_Bruto/<AAAA-MM>/<chave>.xml` (`AAAA-MM` de `parsed.dh_emi[:7]`, ou `sem_data`). Qualquer exceção marca a chave como `erro` com o texto da exceção (para `ValueError("resposta sem NFe")`, o detalhe é exatamente "resposta sem NFe") e o laço continua.
- Emitir `fila_atualizada` a cada chave e `progress_info` com "empresa, posição/total, chave".
- Em esperas de 60 s ou mais, `_esperar` emite `progress_info` a cada passo com a contagem regressiva: `Pausa por consumo indevido (656): mm:ss restantes`.
- `finished_summary` é emitido sempre, inclusive nos encerramentos antecipados.

- [ ] **Step 4: Rodar tudo**

Run: `python -m pytest -q`
Expected: todos passando

- [ ] **Step 5: Commit**

```bash
git add src/nfce_sae_worker.py tests/test_nfce_sae_worker.py
git commit -m "feat: download do SAE com recuo no 656 e tratamento de erros"
```

---

### Task 9: Tela — aba 1

**Files:**
- Modify: `src/ui/main_window.py:309-349` (aviso e caixa nova), `:754-781` (configuração), `:1097-1213` (início, encadeamento e fim)

**Interfaces:**
- Consumes: `NfceSaeWorker` (Tasks 7 e 8)
- Produces, em `MainWindow`:
  - `self.chk_nfce_sae: QCheckBox`, texto "Baixar NFC-e de emissão própria (SAE SEFAZ-SP, últimos 100 dias)", desmarcada de início, salva em `app_config` na chave `nfce_sae_ativo` (`"1"` ou `"0"`)
  - `_carregar_targets_ativos(self) -> list[EmpresaTarget]` — o laço de `main_window.py:1124-1159` extraído em método, para a Task 10 reaproveitar
  - `self.sae_worker: NfceSaeWorker | None`

- [ ] **Step 1: Implementar**

- A validação "Selecione pelo menos NF-e ou CT-e" passa a aceitar também só a NFC-e marcada; o texto vira "Selecione pelo menos NF-e, CT-e ou NFC-e."
- Com NF-e ou CT-e marcados, o `DownloadWorker` roda primeiro; em `_on_download_finished`, se a caixa da NFC-e estiver marcada e a parada não tiver sido pedida, iniciar o `NfceSaeWorker` com os mesmos `targets` e manter os botões de início desativados até `_on_sae_finished`. Com só a NFC-e marcada, iniciar o `NfceSaeWorker` direto.
- O botão "Parar" chama `request_stop` no worker que estiver rodando.
- `_on_sae_finished(summary)` reativa os botões, atualiza a tabela de documentos e registra: `NFC-e via SAE finalizado ({Empresas} empresa(s)) | Listadas: {Listadas} | Enfileiradas: {Enfileiradas} | Baixadas: {NFCe_Saida} | Eventos: {Eventos} | Fora do prazo: {Fora_Prazo} | Erros: {Erros}`.
- Acrescentar ao aviso do topo a linha: "• <b>NFC-e de emissão própria (SP)</b>: baixada pelo SAE-NFC-e da SEFAZ-SP (listagem e download por chave), limitada aos últimos 100 dias."

- [ ] **Step 2: Verificar que nada quebrou**

Run: `python -m pytest -q`
Expected: todos passando

Run: `python -c "import os; os.environ['QT_QPA_PLATFORM']='offscreen'; from PySide6.QtWidgets import QApplication; import tempfile, pathlib; from src.storage import FiscalStorage; from src.ui.main_window import MainWindow; a=QApplication([]); w=MainWindow(FiscalStorage(pathlib.Path(tempfile.mkdtemp())/'x.db')); print(w.chk_nfce_sae.isChecked())"`
Expected: `False`

- [ ] **Step 3: Commit**

```bash
git add src/ui/main_window.py
git commit -m "feat: opção de NFC-e via SAE na aba de download"
```

---

### Task 10: Tela — fila na aba 4

**Files:**
- Create: `src/ui/fila_widget.py`
- Modify: `src/ui/main_window.py:571-677` (`_build_tab_chaves`)
- Test: `tests/test_fila_widget.py`

**Interfaces:**
- Consumes: `triar_chaves_sae` (Task 6); `enfileirar`, `contar_fila`, `listar_fila`, `reabrir_erros` (Task 2); `NfceSaeWorker` (Tasks 7 e 8); `MainWindow._carregar_targets_ativos` (Task 9)
- Produces:
  - `class FilaWidget(QGroupBox)`, título "3. Fila de Download (NFC-e SAE)"
  - `__init__(self, storage: FiscalStorage, obter_texto: Callable[[], str], obter_targets: Callable[[], list[EmpresaTarget]], obter_saida: Callable[[], str], obter_estrutura: Callable[[], str], registrar: Callable[[str, str], None], parent=None)`
  - Sinal `documentos_atualizados = Signal()`
  - `atualizar(self) -> None` — relê contadores e tabela do banco
  - Botões `btn_enfileirar` ("Enfileirar chaves"), `btn_processar` ("Processar fila"), `btn_reprocessar` ("Reprocessar erros"), `btn_parar` ("Parar"); rótulo `lbl_contadores`; tabela `tbl_fila` com colunas "Chave", "Empresa", "Status", "cStat", "Detalhe", "Atualizado em"

- [ ] **Step 1: Escrever o teste**

```python
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

def test_enfileirar_e_contadores(tmp_path):
    app = QApplication.instance() or QApplication([])
    st = FiscalStorage(tmp_path / "w.db")
    st.upsert_empresa(CNPJ_EMPRESA, "EMPRESA TESTE", uf="SP", ambiente=1)
    w = FilaWidget(st, lambda: f"{NFCE_SP}\n{NFE55_SP}", lambda: [], lambda: str(tmp_path),
                   lambda: "tipo_mes", lambda nivel, msg: None)
    relatorio = w.enfileirar_chaves()
    assert "1 chave(s) enfileirada(s)" in relatorio and "modelo diferente de 65: 1" in relatorio
    assert w.lbl_contadores.text() == "Pendentes: 1 | Baixadas: 0 | Fora do prazo: 0 | Erros: 0"
    assert w.tbl_fila.rowCount() == 1 and w.tbl_fila.item(0, 0).text() == NFCE_SP
```

`enfileirar_chaves(self) -> str` devolve o texto do relatório (o botão mostra esse texto num `QMessageBox`; o teste chama o método direto para não abrir diálogo).

- [ ] **Step 2: Rodar e ver falhar**

Run: `python -m pytest tests/test_fila_widget.py -q`
Expected: FAIL com `ModuleNotFoundError`

- [ ] **Step 3: Implementar**

- Relatório, uma informação por linha: `{n} chave(s) enfileirada(s)`, `{n} já baixada(s) ou já na fila`, e uma linha `{motivo}: {n}` por motivo de recusa com quantidade maior que zero. Origem das chaves enfileiradas: sempre `colado`, porque o arquivo importado preenche o mesmo campo de texto; a origem `arquivo` fica reservada.
- "Processar fila": chama `obter_targets()`, mantém só as empresas com pendências na rota `sae`, inicia `NfceSaeWorker(modo="so_baixar")`, liga `log_msg` a `registrar` e `fila_atualizada` a `atualizar`; ao terminar, emite `documentos_atualizados`. Sem pendências, informar "Nenhuma chave pendente na fila." Enquanto roda, `btn_processar` fica desativado e `btn_parar` ativado.
- "Reprocessar erros": `reabrir_erros("sae")` e `atualizar()`.
- A tabela mostra até 2000 linhas de `listar_fila("sae")`.
- Em `_build_tab_chaves`, criar o widget depois do grupo do portal e antes de `self.tbl_keys`, passando `lambda: self.txt_chaves.toPlainText()`, `self._carregar_targets_ativos`, e os mesmos valores de pasta de saída e estrutura usados em `_on_query_keys`. Ligar `documentos_atualizados` a `_refresh_documents_table`. Chamar `atualizar()` ao final de `_on_sae_finished` da Task 9.

- [ ] **Step 4: Rodar tudo**

Run: `python -m pytest -q`
Expected: todos passando

- [ ] **Step 5: Commit**

```bash
git add src/ui/fila_widget.py src/ui/main_window.py tests/test_fila_widget.py
git commit -m "feat: fila de download da NFC-e na aba de consulta por chave"
```

---

### Task 11: Documentação e validação em homologação

**Files:**
- Modify: `README.md` (seção "Regras Oficiais da SEFAZ Implementadas")

- [ ] **Step 1: Atualizar o README**

Acrescentar o item "NFC-e de emissão própria (SAE-NFC-e, SEFAZ-SP)": os dois webservices, limite de 100 dias, limite por IP com recuo automático no `656`, exigência do e-CNPJ do próprio emitente, `protNFe` reconstruído com a resposta bruta guardada em `SAE_Bruto`, e a fila da aba 4. Corrigir também a linha do CT-e, que afirma existir consulta por chave (`consChCTe`): o `CTeDistribuicaoDFe` só consulta por NSU.

- [ ] **Step 2: Rodar a suíte inteira**

Run: `python -m pytest -q`
Expected: todos passando, sem avisos novos

- [ ] **Step 3 (com o usuário): validar em homologação com A1 real**

Roteiro, na ordem, anotando o resultado de cada item em `docs/referencias/sae/validacao.md`:

1. Rodar `python tools/sae_wsdl.py <CNPJ> --ambiente 2`, se ainda não foi feito na Task 4, e conferir as constantes.
2. Listar e baixar para uma empresa em homologação. Abrir uma resposta em `SAE_Bruto` e conferir com a seção 5.3 da especificação: nomes dos grupos, presença de `dhInc` e `nProt`, formato dos eventos.
3. Importar um `nfeProc` montado no sistema contábil do escritório. Se for recusado, ou se o `dhInc` não servir como data de recebimento, abrir tarefa para a alternativa pelo `NFCeConsultaProtocolo4`.
4. Com uma fila de pelo menos 200 chaves, observar se aparece `656` com intervalo de 2 s e ajustar `SAE_INTERVALO_INICIAL_SEG`.
5. Se houver filial com certificado da matriz, testar e anotar se o retorno é `203`.

- [ ] **Step 4: Commit**

```bash
git add README.md docs/referencias/sae
git commit -m "docs: NFC-e via SAE no README e resultado da validação em homologação"
```
