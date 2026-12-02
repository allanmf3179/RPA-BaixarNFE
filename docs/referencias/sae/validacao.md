# Validação do SAE-NFC-e em homologação

Roteiro para executar com um certificado A1 real (e-CNPJ de empresa de SP) no ambiente de homologação. Faça os itens na ordem e preencha o "Resultado" de cada um. Nada aqui foi executado ainda.

Data da validação: ____________  Empresa/CNPJ (homologação): ____________________

## 1. Conferir as constantes com o WSDL

**O que fazer**

```
python tools/sae_wsdl.py <CNPJ> --ambiente 2
```

(se isso já foi feito na Task 4, reaproveite o resultado e anote aqui).

**O que observar**

- O namespace do WSDL de cada serviço confere com `NS_WSDL_SAE_LISTAGEM` e `NS_WSDL_SAE_DOWNLOAD` em `src/config.py`?
- As `soapAction` conferem com `SAE_ACTION_LISTAGEM` e `SAE_ACTION_DOWNLOAD`?
- Os endereços de homologação conferem com `SAE_ENDPOINTS`?

Resultado:

## 2. Listar e baixar para uma empresa em homologação

**O que fazer**

Na Aba 1, marque "Baixar NFC-e de emissão própria (SAE SEFAZ-SP, últimos 100 dias)" e baixe a empresa em homologação. Depois abra uma resposta em `<pasta de saída>/<CNPJ>/SAE_Bruto/AAAA-MM/<chave>.xml` e compare com a seção 5.3 da especificação (`docs/superpowers/specs/2026-12-02-fila-nfce-sae-design.md`).

**O que observar**

- Nomes dos grupos da resposta, presença de `dhInc` e `nProt`, formato dos eventos.
- (a) O namespace do WSDL, a `soapAction` e o elemento `nfeDadosMsg` da requisição/resposta reais conferem com as constantes de `src/config.py`?
- (b) O conteúdo de `procEventoNFe` na resposta real traz um elemento chamado `evento`? O leitor em `src/sae_client.py` supõe esse nome; se for outro, os eventos são ignorados sem erro (a nota baixa com 0 evento). A resposta bruta em `SAE_Bruto` mostra o nome certo. Se houver eventos na nota, compare o número de eventos no registro com o da resposta bruta.

Resultado:

## 3. Importar um `nfeProc` no sistema contábil do escritório

**O que fazer**

Pegue um XML gravado em `NFCe_Saida` e importe no sistema contábil do escritório.

**O que observar**

- O sistema aceitou o `nfeProc` com o `protNFe` reconstruído?
- O `dhInc` serviu como data de recebimento (`dhRecbto`)?
- Se foi recusado, ou se o `dhInc` não serve como data de recebimento: abrir tarefa para a alternativa pelo `NFCeConsultaProtocolo4`.

Resultado:

## 4. Fila com pelo menos 200 chaves: cadência e `656`

**O que fazer**

Enfileire pelo menos 200 chaves (Aba 4, "Enfileirar chaves") e rode "Processar fila".

**O que observar**

- Aparece `cStat 656` com o intervalo de 2 s entre chamadas? Em que chamada?
- Se aparecer, qual intervalo evita o `656`? Ajustar `SAE_INTERVALO_INICIAL_SEG` em `src/config.py` conforme o resultado.
- A pausa e o recuo (5, 10, 20, 40, 60 min) se comportaram como o esperado, e a contagem regressiva apareceu?

Resultado:

## 5. Filial com certificado da matriz

**O que fazer**

Se houver uma filial, tente baixar as notas dela usando o certificado da matriz.

**O que observar**

- O retorno é `cStat 203`? Qual a mensagem exata?
- Se baixar normalmente, anote isso: o README hoje diz que filial com certificado da matriz não foi validada.

Resultado:
