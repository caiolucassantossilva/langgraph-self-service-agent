---
slug: emissao-nfe
title: Como emitir uma NF-e
module: FIS
---
A nota fiscal eletrônica de saída é emitida a partir de um pedido de venda faturado ou de forma avulsa.

## Emitir a partir de um pedido

1. Em **Vendas > Pedidos**, abra o pedido com status Aprovado.
2. Clique em **Faturar**. O sistema gera a nota com os itens, impostos e dados do cliente.
3. Confira a natureza da operação e o CFOP sugeridos.
4. Clique em **Transmitir**. A nota vai para a SEFAZ e o status muda para Em processamento.
5. Com a autorização, o status vira Autorizada e o DANFE fica disponível para impressão ou envio por e-mail.

## Emitir uma nota avulsa

Use **Fiscal > Notas de saída > Nova nota** para remessas, devoluções e outras operações sem pedido. Preencha destinatário, itens e natureza da operação; os impostos são calculados pelas regras tributárias cadastradas.

## Contingência

Se a SEFAZ estiver fora do ar, o sistema oferece a emissão em contingência (SVC). As notas emitidas assim são transmitidas automaticamente quando o serviço volta. Acompanhe em **Fiscal > Monitor de NF-e**.
