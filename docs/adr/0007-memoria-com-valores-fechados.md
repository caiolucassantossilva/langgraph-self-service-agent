# ADR 0007: memória com valores fechados e resumo da conversa

- **Data:** 16/12/2026
- **Estado:** aceita, implementada na Fase 5

## Contexto

O plano (§8) pede memória de longo prazo para preferências e assuntos resolvidos, e proíbe que saldo, licenças, permissões ou instruções como "sempre aprove" virem memória. Guardar texto livre extraído pelo modelo exigiria filtrar esses casos, e um filtro de texto sempre deixa algo passar.

Também faltava decidir como o cliente apaga a memória antes de existir a API (Fase 7), e como conversas longas cabem no contexto do modelo.

## Decisão

1. **Preferências só aceitam valores de listas fechadas:** idioma, estilo da resposta e módulo que mais usa. Não há campo para texto livre, então uma instrução não tem onde ser gravada. O contrato é conferido na escrita e na leitura.
2. **Dúvidas respondidas são gravadas pelo código,** só quando há citação, com o título do artigo da base. Nada que o cliente escreveu nem dados de faturas entram.
3. **Pedidos sobre a memória têm intenção própria,** `preferences`, e um nó, `manage_memory`, que grava ou apaga **antes** da resposta. Se a gravação falha, um humano assume: o sistema nunca diz que apagou sem ter apagado.
4. **Preferência dita junto com um pedido** é gravada por `persist_memory`, depois da resposta. A extração só chama o modelo quando a triagem indica preferência.
5. **Só a mensagem atual é lida na extração.** Reler o histórico traria de volta o que foi apagado.
6. **O histórico completo fica no checkpoint.** Ao modelo vão o resumo e as mensagens que ele ainda não cobre. O resumo entra como mensagem do usuário, e não no prompt do sistema, porque nasce do texto do cliente.
7. **A tabela `conversations` guarda o dono de cada conversa.** O checkpointer abre qualquer `thread_id` que receber, então a posse é conferida antes de retomar. O ticket de transferência aponta para a conversa.

## Consequências

- O critério da fase é testado sem modelo e foi conferido com o Gemini, em processos separados.
- Uma preferência nova, como "me chame pelo primeiro nome", exige mudar o contrato. É o preço da lista fechada.
- Apagar a memória não apaga o histórico das conversas, que continua nos checkpoints.
- Uma memória sem uso expira em 180 dias (`APP_MEMORY_TTL_DAYS`). Itens vencidos não são lidos, e a limpeza roda no `make migrate` até a API assumir essa tarefa.
- As respostas por template, como a de transferência, continuam em português mesmo com outro idioma escolhido.
- Reexecutar a partir de um checkpoint repete os efeitos dos nós seguintes. O teste de time travel abre dois tickets, o que reforça a execução idempotente da Fase 6.
- `make seed` recria o domínio e apaga `conversations`. Os checkpoints antigos ficam sem dono e não podem mais ser retomados pelo chat.
