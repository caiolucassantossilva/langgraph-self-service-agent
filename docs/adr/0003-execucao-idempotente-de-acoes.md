# ADR 0003: execução idempotente de ações

- **Data:** 14/12/2026
- **Estado:** aceita, implementada na Fase 2

## Contexto

O nó do LangGraph que executa uma ação pode rodar mais de uma vez: retomada após uma queda, uma nova tentativa do cliente ou dois operadores aprovando juntos. Uma mutação como conceder crédito não pode se repetir.

## Decisão

O `ActionExecutor` faz tudo em uma transação:

1. Insere a proposta em `action_executions` com `ON CONFLICT (proposal_id) DO NOTHING`. Se nada foi inserido, devolve o resultado já gravado, com `replayed=True`.
2. Aplica a mutação em um `SAVEPOINT`, com `SELECT ... FOR UPDATE` no registro alterado.
3. Grava o resultado e o evento de auditoria.

| Situação | Comportamento |
|---|---|
| Mesma proposta, em sequência ou em paralelo | Uma execução; as outras releem o resultado |
| Violação de regra (ex.: crédito acima do saldo) | Falha gravada e definitiva; repetir devolve a mesma falha |
| Erro inesperado (banco, bug) | Tudo é desfeito, inclusive a reserva; a proposta pode ser repetida |
| Mesmo `proposal_id` com outra ação ou outro tenant | `ProposalConflict`, sem dizer qual dos dois |
| `cancel_contract` | `ActionNotExecutable`, antes de tocar no banco |

A restrição única faz o papel de trava: a segunda transação espera a primeira terminar e então encontra o conflito. O isolamento é o padrão do Postgres, `READ COMMITTED`.

## Alternativas consideradas

- **Advisory lock por proposta, inserindo só no fim.** Funciona, mas a garantia passaria a depender de todo chamador usar a trava. Com a restrição única, o banco garante sozinho.
- **`SERIALIZABLE`.** Exige repetir transações em conflito e não acrescenta nada ao caso, já que as linhas disputadas são travadas explicitamente.

## Consequências

- O status `running` existe só dentro da transação e nunca aparece após o commit.
- Créditos concorrentes de propostas **diferentes** são serializados pela trava na fatura. Um teste com seis créditos de 40% do saldo confirma que só dois passam. Sem a trava, o mesmo teste falhou em 5 de 5 execuções.
- O executor não verifica risco nem aprovação. Isso é da política (Fase 6), que decide antes se a ação pode ser executada.
