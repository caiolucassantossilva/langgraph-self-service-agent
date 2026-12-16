---
slug: regras-tributarias
title: Cadastrar regras tributárias por produto e operação
module: FIS
---
As regras tributárias definem como ICMS, IPI, PIS e COFINS são calculados em cada nota. O sistema escolhe a regra pela combinação de produto, natureza da operação, UF de origem e de destino.

## Criar uma regra

1. Acesse **Fiscal > Tabelas > Regras tributárias** e clique em **Nova regra**.
2. Informe a natureza da operação e as UFs de origem e destino.
3. Selecione os produtos ou grupos de produtos atendidos.
4. Preencha CST, alíquotas e base de cálculo de cada imposto.
5. Defina a vigência. Regras com vigência sobreposta para a mesma combinação não são aceitas.

## Simular antes de usar

Em **Simular cálculo**, informe um produto e uma operação para ver qual regra seria aplicada e o valor resultante. Use a simulação antes de alterar regras que já estão em uso.

## Erro NX-3002 Nenhuma regra encontrada

A nota não pode ser calculada porque nenhuma regra cobre a combinação de produto, operação e UF. Crie a regra ou amplie uma existente.
