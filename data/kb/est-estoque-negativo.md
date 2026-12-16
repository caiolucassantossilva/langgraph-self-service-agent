---
slug: estoque-negativo
title: Erro de saldo insuficiente ou estoque negativo
module: EST
---
O erro **NX-4021 Saldo insuficiente** aparece quando uma saída (venda, requisição ou transferência) pede mais do que o saldo disponível no depósito.

## Por que acontece

- A entrada da mercadoria ainda não foi lançada (nota de compra pendente).
- O saldo está reservado para outro pedido.
- A saída está apontando para o depósito errado.
- Há um inventário aberto bloqueando o depósito.

## Como resolver

1. Consulte **Estoque > Saldos** para ver saldo físico, reservado e disponível por depósito.
2. Lance a entrada pendente ou libere a reserva, se fizer sentido.
3. Se a empresa trabalha com estoque negativo, um supervisor pode habilitar a opção por depósito em **Estoque > Parâmetros**. Não recomendamos para itens com controle de lote.
