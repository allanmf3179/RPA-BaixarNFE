# RPA Fiscal XML Downloader (CT-e, NF-e Entrada e NF-e Saída)

Aplicação desktop em **Python (PySide6)** para download, manifestação, organização e conciliação de arquivos XML de **CT-e**, **NF-e de Entrada** e **NF-e de Saída** utilizando **Certificado Digital A1 (`.pfx` / `.p12`)**.

---

## Pesquisa de Projetos no GitHub (Referências Técnicas)

Durante a concepção deste projeto, foram analisados diversos projetos open-source no GitHub sobre download de XMLs via WebServices da SEFAZ:

1. **`TadaSoftware/PyNFe`** — Biblioteca tradicional em Python para comunicação SOAP com WebServices da SEFAZ (`NFeDistribuicaoDFe`, `CTeDistribuicaoDFe`, `NFeRecepcaoEvento4`, `NFeConsultaProtocolo4`).
2. **`akretion/nfelib`** — Biblioteca moderna em Python com *bindings* gerados via `xsdata` a partir dos XSDs oficiais da SEFAZ (NF-e, CT-e, MDF-e, NFS-e).
3. **`danimaribeiro/PyTrustNFe`** — Implementação em Python de envelopes SOAP e leitura de certificado A1 para consulta de distribuição DF-e.
4. **`ioiopos/nfe_consulta`** — Aplicação desktop Python + Tkinter para consulta `NFeDistribuicaoDFe` com controle de `ultNSU` e temporizador de cooldown (prevenção de `cStat 656`).
5. **`JannioFSantos/DownloadXMLNf-e`** — Aplicativo desktop Python + Tkinter com leitura de certificado `.pfx` e controle de NSU.
6. **`maia-andre/notas-fiscais-sefaz`** — Automação Python para busca contínua via `NFeDistribuicaoDFe` e armazenamento histórico por NSU.
7. **`DeHor-Labs/mcp-fiscal-brasil`** — Implementação Python moderna usando mTLS com certificado A1 para `NFeDistribuicaoDFe`.
8. **Referências em PHP / C#**: `nfephp-org/sped-nfe` (`docs/metodos/DistDFe.md`) e `ZeusAutomacao/DFe.NET` (`NfeDistDFeInteresse`).

### Por que este projeto usa cliente SOAP + `cryptography` + `signxml` próprio?
No Python 3.13 + Windows, bibliotecas legadas como `PyNFe` costumam enfrentar conflitos com versões antigas de `pyOpenSSL` / `OpenSSL` ao abrir certificados `.pfx`. Aqui utilizamos `cryptography.hazmat.primitives.serialization.pkcs12` + `requests` (mTLS via arquivos PEM temporários removidos imediatamente após o uso) + `lxml` + `signxml` (XMLDSig com namespace padrão sem prefixo `ds:`), garantindo compatibilidade nativa com Python 3.13.

---

## Regras Oficiais da SEFAZ Implementadas

- **NF-e Entrada (`NFeDistribuicaoDFe` + `NFeRecepcaoEvento4`)**:
  - Consulta incremental por `ultNSU` / `maxNSU` no Ambiente Nacional (`www1.nfe.fazenda.gov.br`).
  - Quando a SEFAZ retorna um resumo (`resNFe`), o sistema envia automaticamente o evento assinado de **Manifestação do Destinatário** (`210210` Ciência da Operação ou `210200` Confirmação da Operação) e reconsulta a chave para obter o XML completo (`procNFe`).
  - Controle automático de cooldown (60/65 min) em `cStat 137` e `cStat 656` (Consumo Indevido).
- **CT-e (`CTeDistribuicaoDFe`)**:
  - Consulta incremental por NSU no Ambiente Nacional (`www1.cte.fazenda.gov.br`), baixando `procCTe` e `procEventoCTe` completos diretamente. O `CTeDistribuicaoDFe` só consulta por NSU, não por chave.
- **NF-e Saída**:
  - Pelo padrão oficial da SEFAZ (`NT 2014.002`), o `NFeDistribuicaoDFe` retorna XML completo de saída quando o CNPJ consultado consta em `<autXML>` (além de eventos como CC-e `110110` e Cancelamento `110111`).
  - Para notas de saída próprias sem `<autXML>`, a SEFAZ retorna `cStat 641` (*NF-e indisponível para o emitente*). Na Aba **4. Consulta por Chave / NF-e Saída**, o aplicativo consulta automaticamente o protocolo atualizado na SEFAZ estadual (`NFeConsultaProtocolo4`) e oferece acesso direto ao Portal Nacional da NF-e para download assistido com certificado no navegador.
- **NFC-e de emissão própria (SAE-NFC-e, SEFAZ-SP)**:
  - Só para empresas de SP. Marque a caixa "Baixar NFC-e de emissão própria (SAE SEFAZ-SP, últimos 100 dias)" na Aba 1; ela vem desmarcada e o aplicativo lembra a escolha.
  - Usa os dois webservices do SAE-NFC-e: `NFCeListagemChaves` (lista as chaves do período) e `NFCeDownloadXML` (baixa uma chave por chamada, com os eventos da nota). A autenticação é só o certificado A1 (mTLS), sem assinatura na requisição.
  - O SAE guarda cerca de 100 dias. O aplicativo lista no máximo os últimos 99 dias e, nas execuções seguintes, recomeça 3 dias antes da última listagem concluída, para pegar notas emitidas em contingência e transmitidas depois. Chave fora do prazo (`cStat 207`) fica marcada como "fora do prazo" e não é tentada de novo.
  - Quem consulta é o e-CNPJ do certificado usado na chamada, então só se baixam notas do próprio emitente. Filial com certificado da matriz ainda não foi validada: se a SEFAZ recusar (`cStat 203`), a chave fica com erro e a mensagem aparece na fila.
  - O SAE limita as chamadas por IP, sem publicar o valor. O aplicativo espera 2 s entre as chamadas. No `cStat 656` (consumo indevido) ele pausa por 5, 10, 20, 40 e 60 minutos (o recuo é único para todas as empresas), aumenta o intervalo em 1,5 vez (teto de 10 s) e retoma. Após três `656` seguidos o processamento é encerrado, e uma nova execução só é aceita depois da pausa; isso vale mesmo se o aplicativo for fechado.
  - O `nfeProc` gravado em `NFCe_Saida` traz a `NFe` assinada como o emitente a emitiu. O `protNFe` **não vem pronto da SEFAZ**: o SAE devolve só `nProt` e `dhInc`, e o aplicativo reconstrói o `protNFe` (e o `retEvento` dos eventos) a partir deles, usando `dhInc` como data de recebimento. A resposta original da SEFAZ fica guardada, sem alteração, em `SAE_Bruto/AAAA-MM/<chave>.xml` dentro da pasta da empresa.
  - Atenção ao cancelamento: o cancelamento (e a substituição) só vem junto com a nota no momento do download. Se a nota for cancelada depois de baixada, o aplicativo não fica sabendo: ela continua constando como autorizada, e colar a chave de novo só informa que ela já foi baixada. Por isso, baixe as NFC-e depois de encerrado o prazo de cancelamento.
  - **Fila de download (Aba 4, grupo "3. Fila de Download (NFC-e SAE)")**: a fila fica salva em disco e sobrevive ao fechamento do aplicativo. "Enfileirar chaves" lê o campo de chaves da aba (colado ou importado de `.txt`, `.csv` ou SPED), confere o dígito verificador e mostra quantas entraram, quantas já existiam e quantas foram recusadas (dígito verificador inválido, modelo diferente de 65, UF diferente de SP, empresa não cadastrada). "Processar fila" baixa as pendentes, "Reprocessar erros" reabre as chaves com erro, e "Parar" interrompe, inclusive durante uma pausa do `656`. Os contadores mostram pendentes, baixadas, fora do prazo e com erro.
- **Organizador & Conciliação Local (Aba 5)**:
  - Classifica pastas de XMLs existentes em `NFe_Entrada`, `NFe_Saida`, `CTe`, `Eventos` e `Resumos`, e realiza cruzamento com planilhas de Registro de Entradas/Saídas (`.xls`/`.xlsx`), apontando eventuais notas faltantes.

---

## Instalação e Execução

```bash
pip install -r requirements.txt
python main.py
```

## Testes Automatizados

```bash
pytest -v
```
