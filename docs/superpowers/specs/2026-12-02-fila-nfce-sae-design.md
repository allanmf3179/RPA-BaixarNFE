# Etapa 1 — Fila persistente de download e NFC-e de emissão própria via SAE (SEFAZ-SP)

Data: 2026-12-02
Estado: aguardando revisão

## 1. Contexto

O aplicativo já baixa NF-e de entrada e CT-e pelo `NFeDistribuicaoDFe` e `CTeDistribuicaoDFe`. Falta baixar as notas de **saída** (emissão própria) dos clientes do escritório, em volume alto: mais de 500 notas por cliente por mês, nos modelos 55 e 65.

A proposta inicial era uma fila única, roteada pelo modelo da chave, consultando a SEFAZ a cada 1,5 a 2 segundos. A pesquisa mostrou que isso só funciona para o modelo 65:

- **NF-e 55:** o `NFeDistribuicaoDFe` recusa a consulta por chave feita pelo próprio emitente (`cStat 641`) e limita consultas por chave a 20 por hora. Não existe webservice oficial para o emitente baixar a própria NF-e 55.
- **NFC-e 65 em SP:** a SEFAZ-SP publicou o SAE-NFC-e (Nota Técnica 2026, versão 1.00), com dois webservices: `NFCeListagemChaves` (lista as chaves emitidas num período) e `NFCeDownloadXML` (devolve o XML e os eventos de uma chave).

Por isso o trabalho foi dividido em três etapas, cada uma com especificação própria:

1. **Fila persistente e NFC-e 65 via SAE** (este documento).
2. NF-e 55 pelo Portal Nacional em fila semiautomática, com CAPTCHA resolvido pelo usuário.
3. NF-e 55 via `<autXML>`, com o certificado do próprio escritório.

Ficou decidido manter o aplicativo desktop (PySide6 e SQLite). A alternativa em nuvem foi descartada.

## 2. Objetivo e critérios de sucesso

Baixar automaticamente as NFC-e de emissão própria das empresas de SP cadastradas, sem que o usuário precise informar chaves, e sem provocar bloqueio por consumo indevido.

A etapa está pronta quando:

1. Para uma empresa de SP com NFC-e emitidas, um clique baixa todas as notas dos últimos 100 dias que ainda não estão no catálogo, com os eventos, e as grava em pastas `NFCe_Saida` e no SQLite.
2. Fechar o aplicativo no meio da execução e abrir de novo retoma de onde parou, sem baixar de novo o que já foi baixado.
3. Um `cStat 656` nunca gera repetição imediata: a execução pausa, aumenta o intervalo e retoma sozinha.
4. Chaves coladas ou importadas de arquivo, de modelo 65 e de empresa de SP cadastrada, entram na fila e são baixadas. As demais são devolvidas num relatório com o motivo.
5. Os testes existentes continuam passando.

## 3. Fora do escopo

- Rotas de NF-e 55 (etapas 2 e 3).
- Correção da consulta de CT-e por chave. O `CTeDistribuicaoDFe` não tem `consChCTe`, então `KeyQueryWorker._query_cte` provavelmente falha hoje; fica registrado, sem alteração.
- NFC-e de outras UFs e NFS-e.
- Execução agendada ou em segundo plano com o aplicativo fechado.
- Suporte a CNPJ alfanumérico fora do código novo desta etapa. A leitura do CNPJ do certificado (`certificado.py`) e as consultas existentes continuam só numéricas.
- Chaves escritas com espaços, como no DANFE (grupos de 4 dígitos).

## 4. Regras do SAE-NFC-e que o desenho respeita

Fonte: Nota Técnica 2026 "Serviços de Apoio à Escrituração da NFC-e", versão 1.00, e os XSDs oficiais.

| Regra | Valor |
|---|---|
| Quem consulta | O CNPJ do certificado e-CNPJ usado na chamada |
| Listagem | Por `dataHoraInicial` (obrigatória) e `dataHoraFinal` (opcional), formato `AAAA-MM-DDThh:mm` |
| Chaves por resposta | No máximo 2000; acima disso vem `cStat 101` e `dhEmisUltNfce` |
| Histórico | 100 dias para listagem e para download ("inicialmente") |
| Download | Uma chave por chamada; devolve a `NFe` assinada, `nProt`, `dhInc` e os eventos |
| Cadência | Limite por IP por minuto, valor não publicado; estouro devolve `cStat 656` |
| Chave | 44 posições, com CNPJ alfanumérico: `[0-9]{6}[A-Z0-9]{12}[0-9]{26}` |
| Assinatura na requisição | Não há; só mTLS |

Endereços:

- Produção: `https://nfce.fazenda.sp.gov.br/ws/NFCeListagemChaves.asmx` e `.../NFCeDownloadXML.asmx`
- Homologação: `https://homologacao.nfce.fazenda.sp.gov.br/ws/...`

## 5. Arquitetura

Cinco arquivos novos, cada um com uma responsabilidade (`chaves.py`, `sae_client.py`, `sae_montagem.py`, `nfce_sae_worker.py` e `ui/fila_widget.py`), uma tabela nova no SQLite e ajustes pequenos em arquivos existentes.

### 5.1 `src/chaves.py` (novo)

Trata chaves de acesso, sem depender de rede nem de banco.

- `extrair_chaves(texto) -> list[str]`: encontra chaves em texto livre com a expressão `(?<![0-9A-Z])\d{6}[0-9A-Z]{12}\d{26}(?![0-9A-Z])`, sem repetição e na ordem de aparição. Serve para texto colado, `.txt`, `.csv` e SPED, porque nesses arquivos a chave aparece contígua.
- `validar_dv(chave) -> bool`: módulo 11 com pesos de 2 a 9 da direita para a esquerda. Cada caractere vale seu código ASCII menos 48, o que mantém o valor dos dígitos e cobre o CNPJ alfanumérico.
- `decodificar(chave) -> ChaveInfo`: código da UF, ano e mês, CNPJ do emitente, modelo, série e número.

A validação do dígito verificador descarta números de 44 posições que não são chaves.

### 5.2 `src/sae_client.py` (novo)

Fala com os dois webservices.

- `build_listagem_soap(tp_amb, dh_inicial, dh_final)` e `build_download_soap(tp_amb, chave)`.
- `parse_listagem_response(xml) -> ListagemResponse` com `c_stat`, `x_motivo`, `chaves` e `dh_emis_ult_nfce`.
- `parse_download_response(xml) -> DownloadResponse` com `c_stat`, `x_motivo`, a `NFe`, o `nProt`, o `dhInc` e a lista de eventos.
- `SaeClient(certificado)` com `listar_chaves(...)` e `baixar_xml(...)`.

O envio mTLS reaproveita `SefazClient._post_soap12`, que passa a ser uma função de módulo em `sefaz_client.py` para poder ser usada pelos dois clientes.

**Envelope SOAP.** A nota técnica manda seguir o padrão do Manual de Orientação do Contribuinte, mas não informa o namespace do WSDL nem a operação, e o WSDL só responde com certificado (devolve 403 sem ele). O primeiro passo da implementação é obter o WSDL de homologação com um A1 cadastrado e guardá-lo em `docs/referencias/sae/`. Os dois namespaces e as duas ações ficam como constantes em `config.py`. Até a confirmação, o valor de partida é o padrão do manual: `nfeDadosMsg` no namespace `http://www.portalfiscal.inf.br/nfe/wsdl/<NomeDoServiço>`, com SOAP 1.2.

### 5.3 `src/sae_montagem.py` (novo)

Converte a resposta do SAE em arquivos no formato que os sistemas contábeis esperam.

O SAE não devolve um `nfeProc` padrão. Devolve um grupo com `dhInc`, `nProt` e a `NFe` assinada. A função `montar_nfe_proc(resposta)` monta o `nfeProc` versão 4.00 com a `NFe` e um `protNFe` construído com valores reais:

- `chNFe`: a chave consultada.
- `nProt`: o devolvido pelo SAE.
- `dhRecbto`: o `dhInc` devolvido.
- `digVal`: o `DigestValue` da assinatura da própria `NFe`.
- `tpAmb` e `verAplic`: os da resposta.
- `cStat 100` e `xMotivo` "Autorizado o uso da NF-e".

`montar_proc_evento(evento)` faz o equivalente para cada evento, com `retEvento` e `cStat 135`.

Três cuidados:

1. O conteúdo de `infNFe` não pode mudar, porque a assinatura do emitente cobre esse bloco. Um teste compara a canonicalização de `infNFe` antes e depois da montagem.
2. A resposta bruta do SAE é gravada em disco ao lado, em `<saída>/<CNPJ>/SAE_Bruto/<AAAA-MM>/<chave>.xml`, para auditoria.
3. O `protNFe` montado é uma reconstrução. O `dhRecbto` e o `cStat` podem diferir do protocolo original (por exemplo, autorização fora de prazo é `cStat 150`). Isso é conferido com a primeira resposta real em homologação. Se o `dhInc` não servir como data de recebimento, a alternativa é buscar o protocolo real pelo `NFCeConsultaProtocolo4` de SP, ao custo de uma chamada a mais por nota.

### 5.4 Fila em `src/storage.py`

Tabela nova:

```sql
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
```

- `rota`: `sae` nesta etapa. A coluna existe para as etapas 2 e 3 usarem a mesma fila.
- `status`: `pendente`, `baixado`, `fora_prazo` ou `erro`.
- `origem`: `listagem`, `colado` ou `arquivo`.

Métodos novos em `FiscalStorage`:

- `enfileirar(chaves, empresa_cnpj, ambiente, modelo, rota, origem) -> int`: insere ignorando o que já existe e devolve quantas entraram.
- `proximas_pendentes(rota, empresa_cnpj, ambiente, limite)`.
- `marcar_fila(chave, ambiente, status, c_stat, detalhe)`: incrementa `tentativas`.
- `contar_fila(rota, empresa_cnpj)`: totais por status.
- `reabrir_erros(rota, empresa_cnpj)`: volta `erro` para `pendente`.

Estado do SAE em `app_config`, que já existe:

- `sae_cursor:<cnpj>:<ambiente>`: data e hora até onde a listagem já foi feita.
- `sae_cooldown_ate` e `sae_recuo_min`: pausa e nível de recuo. São **globais**, não por empresa, porque o limite da SEFAZ é por IP.
- `sae_intervalo_seg`: intervalo entre chamadas, 2,0 de início.

### 5.5 `src/nfce_sae_worker.py` (novo)

`NfceSaeWorker(QThread)`, com os mesmos sinais do `DownloadWorker` (`log_msg`, `progress_info`, `finished_summary`) e um sinal `fila_atualizada`. Fica em arquivo próprio porque `workers.py` já tem mais de 600 linhas.

Recebe a lista de empresas (`EmpresaTarget`) e um modo: `listar_e_baixar` (aba 1) ou `so_baixar` (processar a fila da aba 4).

### 5.6 Ajustes em arquivos existentes

- `xml_processor.py`: NF-e de modelo 65 emitida pela empresa passa a ter categoria `NFCe_Saida`. A leitura da chave em NF-e e em evento deixa de descartar letras, para aceitar CNPJ alfanumérico.
- Pontos que enumeram categorias ganham `NFCe_Saida`: o resumo de `DownloadWorker` em `workers.py`, e em `ui/main_window.py` o filtro de categoria da aba de documentos, o resumo de fim de download e os indicadores. A conciliação por número em `organizer.py` continua só com `NFe_Saida`, porque a numeração da NFC-e é independente da NF-e.
- Notas de modelo 65 que já estão no catálogo como `NFe_Saida` não são reclassificadas nem movidas de pasta.
- `sefaz_client.py`: `_post_soap12` vira função de módulo.
- `config.py`: endereços, namespaces e ações do SAE.
- `ui/main_window.py` e `ui/fila_widget.py` (novo): descritos na seção 8.
- `README.md`: seção sobre NFC-e via SAE.

## 6. Fluxo

Para cada empresa ativa com UF igual a SP (as demais são puladas com aviso no registro):

**Fase de listagem** (só no modo `listar_e_baixar`)

1. Calcula o início: o cursor salvo menos 3 dias, limitado a 99 dias atrás. Sem cursor, 99 dias atrás. Os 3 dias de sobreposição cobrem notas emitidas em contingência e transmitidas depois; a duplicidade é barrada pela chave primária da fila. São 99 dias, e não 100, para dar margem de relógio.
2. Chama `NFCeListagemChaves` sem data final.
3. Enfileira as chaves que ainda não têm XML completo no catálogo.
4. Se vier `cStat 101`, repete a partir de `dhEmisUltNfce`. Se essa data não avançar em relação à chamada anterior, encerra a listagem com erro, para não entrar em laço.
5. Com `cStat 100` ou `107`, grava o cursor com a data e hora do início desta execução.

Datas e horas são montadas no fuso de Brasília com deslocamento fixo de -3 horas, sem depender da base de fusos do sistema.

**Fase de download**

1. Pega as pendentes da empresa, em lotes.
2. Para cada chave: chama `NFCeDownloadXML`, monta o `nfeProc` e os eventos, grava os arquivos e o catálogo pelo caminho já existente (`parse_xml_document`, `save_xml_organized`, `upsert_documento`), grava a resposta bruta e marca `baixado`.
3. Espera `sae_intervalo_seg` entre chamadas. O intervalo vale para os dois serviços, porque o limite é por IP.
4. Verifica o pedido de parada a cada chave e durante qualquer espera.

## 7. Tratamento de erros

| Retorno | Ação |
|---|---|
| `100` ou `200` | Sucesso; zera o recuo |
| `101` | Lista incompleta; continua de `dhEmisUltNfce` |
| `107` | Sem registros; grava o cursor |
| `656` | Pausa global: espera `sae_recuo_min` (5, 10, 20, 40, 60 minutos), multiplica o intervalo por 1,5 até o teto de 10 s, e retoma. Três `656` seguidos sem sucesso entre eles encerram a execução |
| `104` | Início anterior ao limite: refaz uma vez com 99 dias |
| `207` | Marca `fora_prazo`; não tenta de novo |
| `203`, `204`, `205` | Marca `erro` com o motivo |
| `108`, `109` | Serviço paralisado: encerra a execução do SAE com aviso |
| `282`, `285` | Problema no certificado: pula a empresa com aviso |
| `215`, `587`, `588`, `404`, `402`, `102`, `103`, `201`, `202` | Defeito de montagem da requisição: encerra a execução e registra a resposta completa |
| Falha de rede ou XML inválido | Até 3 tentativas por chave, depois `erro` |

A espera do `656` acontece dentro da execução, com contagem regressiva na tela e atenta ao botão "Parar". Se o aplicativo for fechado durante a pausa, `sae_cooldown_ate` impede nova execução antes da hora.

Ponto em aberto que o teste em homologação responde: se uma filial baixa com o certificado da matriz. Enquanto não houver resposta, `203` é erro definitivo com mensagem clara.

## 8. Tela

**Aba 1 (Download SEFAZ).** Caixa nova "Baixar NFC-e de emissão própria (SAE SEFAZ-SP, últimos 100 dias)", desmarcada de início e com o estado salvo. Com ela marcada, "Baixar Empresa Selecionada" e "Baixar TODAS as Empresas Ativas" rodam o `NfceSaeWorker` depois do `DownloadWorker`. O texto do aviso no topo ganha uma linha sobre NFC-e.

**Aba 4 (Consulta por Chave).** Grupo novo "3. Fila de Download (NFC-e SAE)", implementado em `ui/fila_widget.py` para não aumentar `main_window.py`:

- "Enfileirar chaves" lê o campo de chaves já existente, valida, e mostra um relatório: quantas entraram, quantas já existiam, e quantas foram recusadas por motivo (dígito verificador inválido, modelo diferente de 65, UF diferente de SP, empresa não cadastrada).
- "Processar fila" roda o worker no modo `so_baixar`.
- "Reprocessar erros" reabre as chaves em erro.
- Contadores de pendentes, baixadas, fora do prazo e com erro, e tabela das chaves com status e detalhe.

A importação de arquivo já existente (`extrair_chaves_e_numeros_planilha`) passa a usar `chaves.extrair_chaves` para `.txt` e `.csv`, e aceita também arquivos SPED.

## 9. Testes

Automatizados, com `pytest`, sem rede:

- `tests/test_chaves.py`: extração em texto com ruído, chave alfanumérica, dígito verificador válido e inválido, decodificação dos campos.
- `tests/test_sae_client.py`: as duas requisições validadas contra os XSDs oficiais (copiados para `tests/fixtures/sae_xsd/`); leitura de respostas de sucesso, lista incompleta, sem registros e rejeição.
- `tests/test_sae_montagem.py`: `nfeProc` e evento montados; `infNFe` idêntico antes e depois; o resultado passa por `parse_xml_document` com categoria `NFCe_Saida`.
- `tests/test_fila.py`: enfileirar sem duplicar, transições de status, contagem, reabertura de erros, em SQLite temporário.
- `tests/test_nfce_sae_worker.py`: com cliente falso e espera substituída, cobre paginação do `101`, laço barrado quando a data não avança, recuo e retomada no `656`, encerramento no terceiro `656`, `207`, retomada após interrupção, e empresa fora de SP pulada.

Manual, com certificado real em homologação:

1. Obter o WSDL e confirmar namespaces e ações.
2. Listar e baixar para uma empresa, conferindo o formato real da resposta contra a seção 5.3.
3. Importar o `nfeProc` montado no sistema contábil do escritório.
4. Observar a partir de que cadência aparece o `656`, e ajustar o intervalo inicial.
5. Testar filial com certificado da matriz, se houver caso.

## 10. Riscos

- **Namespace e operação SOAP desconhecidos** até obter o WSDL. Mitigação: é o primeiro passo, e os valores ficam em constantes.
- **Limite por IP não publicado.** Mitigação: intervalo configurável, recuo automático e calibragem em homologação.
- **`protNFe` reconstruído** pode não ser aceito por algum sistema contábil ou divergir do original. Mitigação: resposta bruta guardada, teste de importação, e alternativa pelo `NFCeConsultaProtocolo4`.
- **O limite de 100 dias pode mudar** ("inicialmente"). Mitigação: o valor fica em constante e o `cStat 104` é tratado.
- **Notas com mais de 100 dias** não são alcançáveis pelo SAE. Só o sistema emissor do cliente as tem.
