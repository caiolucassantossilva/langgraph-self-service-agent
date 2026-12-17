# ADR 0008: política em código e decisão gravada antes de retomar

- **Data:** 16/12/2026
- **Estado:** aceita, implementada na Fase 6

## Contexto

Uma ação com risco precisa esperar por uma pessoa, às vezes por horas, e o processo pode cair nesse meio tempo. O `interrupt` do LangGraph guarda a pausa no checkpoint, mas não resolve sozinho quem pode decidir, o prazo, duas decisões simultâneas nem uma queda durante a retomada.

Testes com a versão instalada mostraram dois comportamentos importantes:

- Uma decisão malformada não perde a pausa: o `response_schema` a recusa e a thread continua retomável.
- Uma **mensagem nova em uma thread pausada recomeça o grafo e descarta a pausa, sem erro**.

## Decisão

1. **O risco é calculado por uma função pura** (`policy/risk.py`), com os dados lidos do banco e nunca com o que o modelo afirma. A permissão vem antes do risco, e ação sem regra é R4.
2. **A tabela `approvals` é a fonte da verdade.** A decisão é gravada primeiro, o grafo é retomado depois, e `resumed_at` marca o fim. Se o processo cair, a reconciliação encontra as decisões sem `resumed_at` e continua de onde parou.
3. **Só um vence a disputa:** `UPDATE ... WHERE status = 'pending'`. A retomada usa uma trava por conversa, porque há efeitos que não são idempotentes, como abrir um chamado.
4. **Quem decide é conferido no banco:** papel, situação e cliente. Em R3, quem pediu não aprova, e uma restrição da tabela também garante isso.
5. **Quem decide informa o hash do que viu.** Se o conteúdo gravado for outro, a decisão é recusada.
6. **A aprovação vale para o que foi mostrado.** Depois da pausa, os dados e a permissão são relidos. Se mudaram, a ação não é feita e o cliente é avisado.
7. **A última barreira fica junto da execução:** `execute_action` lê a aprovação no banco e não confia na que chegou ao grafo.
8. **Os textos de confirmação e de resultado são templates,** e o "sim" do cliente é lido pelo código. Nenhum modelo participa da proposta em diante.
9. **Mensagem nova com aprovação pendente é recusada** (`ApprovalPending`). Na API, será o erro 409 `approval_pending`.

## Premissas do domínio fictício

- O plano só definia permissão para desbloquear usuários. Aqui, um usuário comum pode pedir chamado e segunda via; crédito, licenças, desbloqueio e cancelamento exigem o administrador.
- Os 10 dias da segunda via contam a partir de hoje, e os R$ 5.000 são o valor original da fatura.

## Consequências

- `interrupt_id` não fica na tabela, ao contrário do plano: ele é lido do checkpoint na hora de retomar, e por isso nunca fica desatualizado.
- A reconciliação e a expiração precisam ser chamadas de tempos em tempos. Desde a Fase 7, a API faz isso; sem ela no ar, use `scripts/approvals.py reconcile`.
- Uma conversa com pedido em R3 fica parada por até 24 horas. O cliente pode abrir outra.
- Nada limita quantas segundas vias seguidas o cliente confirma sozinho. Ele pode adiar a mesma fatura várias vezes, 10 dias de cada vez.
- Entre a conferência e a execução há um intervalo curto. O executor repete as regras com a linha travada, mas não compara de novo com o que foi aprovado.
- Nenhum especialista propõe `open_ticket` ainda, então o caminho R1 só é exercitado em teste.
