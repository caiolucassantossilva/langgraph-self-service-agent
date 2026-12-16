---
slug: conciliacao-bancaria
title: Como fazer a conciliação bancária
module: FIN
---
A conciliação bancária compara os lançamentos do ERP com o extrato do banco e marca o que confere. O que sobra são diferenças a investigar.

## Importar o extrato

1. Baixe o extrato no internet banking no formato OFX.
2. Em **Financeiro > Bancos > Conciliação**, escolha a conta e clique em **Importar extrato**.
3. Selecione o arquivo. Lançamentos já importados são ignorados, então reimportar o mesmo arquivo não duplica nada.

## Conciliar

O sistema sugere pares entre extrato e ERP pelo valor e pela data, com tolerância de 3 dias. Confirme as sugestões em lote com **Aceitar sugestões** e trate o restante à mão:

- Tarifas e juros do banco que não estão no ERP: clique em **Criar lançamento** a partir da linha do extrato.
- Pagamentos agrupados: selecione vários lançamentos do ERP e uma linha do extrato e clique em **Conciliar em grupo**.

## Erro NX-1408 Arquivo OFX inválido

O arquivo não segue o padrão OFX ou é de outra conta. Confira se a agência e a conta do arquivo batem com a conta selecionada.
