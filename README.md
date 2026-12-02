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
  - Consulta incremental por NSU ou chave (`consChCTe`) no Ambiente Nacional (`www1.cte.fazenda.gov.br`), baixando `procCTe` e `procEventoCTe` completos diretamente.
- **NF-e Saída**:
  - Pelo padrão oficial da SEFAZ (`NT 2014.002`), o `NFeDistribuicaoDFe` retorna XML completo de saída quando o CNPJ consultado consta em `<autXML>` (além de eventos como CC-e `110110` e Cancelamento `110111`).
  - Para notas de saída próprias sem `<autXML>`, a SEFAZ retorna `cStat 641` (*NF-e indisponível para o emitente*). Na Aba **3. Consulta por Chave / NF-e Saída**, o aplicativo consulta automaticamente o protocolo atualizado na SEFAZ estadual (`NFeConsultaProtocolo4`) e oferece acesso direto ao Portal Nacional da NF-e para download assistido com certificado no navegador.
- **Organizador & Conciliação Local (Aba 4)**:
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
