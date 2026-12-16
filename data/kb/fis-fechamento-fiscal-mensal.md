---
slug: fechamento-fiscal-mensal
title: Como fazer o fechamento fiscal mensal
module: FIS
---
O fechamento fiscal consolida as notas de entrada e saída do mês, apura os impostos e bloqueia o período para novas alterações. Faça-o depois de lançar todas as notas e antes de gerar as obrigações acessórias.

## Antes de começar

- Confira se todas as NF-e do mês foram autorizadas: notas pendentes de transmissão ficam fora da apuração.
- Em **Fiscal > Conferência**, rode o relatório "Notas sem escrituração" e resolva o que aparecer.
- Garanta que o fechamento financeiro do mês anterior já foi concluído.
- O usuário precisa do perfil **Fiscal - Supervisor**.

## Passo a passo

1. Acesse **Fiscal > Fechamento > Fechamento mensal**.
2. Selecione a filial e a competência (mês e ano).
3. Clique em **Pré-validar**. O sistema lista divergências entre escrituração e documentos.
4. Corrija as divergências e repita a pré-validação até não restar nenhuma.
5. Clique em **Apurar impostos**. ICMS, IPI, PIS e COFINS são calculados por filial.
6. Revise os totais em **Resumo da apuração** e clique em **Fechar período**.

Depois de fechado, o período não aceita novas notas nem alterações. As guias de recolhimento ficam disponíveis em **Fiscal > Guias**.

## Reabrir um período fechado

Só o perfil Fiscal - Supervisor pode reabrir, em **Fiscal > Fechamento > Reabrir período**, informando o motivo. A reabertura fica registrada na auditoria e exige refazer a apuração.

## Erros comuns

- **NX-3101 Período com notas pendentes:** há notas não autorizadas na competência. Transmita ou cancele as notas antes de fechar.
- **NX-3104 Apuração desatualizada:** alguma nota mudou depois da apuração. Clique em Apurar impostos de novo.
