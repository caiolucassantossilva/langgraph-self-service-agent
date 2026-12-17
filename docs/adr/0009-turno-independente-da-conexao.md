# ADR 0009: turno independente da conexão HTTP

- **Data:** 16/12/2026
- **Estado:** aceita, implementada na Fase 7

## Contexto

Um turno leva de 2 a mais de 20 segundos e pode abrir chamado ou executar uma ação. Nesse tempo o cliente pode desconectar, reenviar a mensagem ou mandar outra, e o processo pode cair. Se o turno vivesse dentro da requisição, uma conexão perdida o cortaria no meio, e um reenvio o repetiria.

## Decisão

1. **O turno roda em uma tarefa própria.** A requisição só acompanha. Se o cliente sai, o turno termina e a resposta fica gravada em `turns`.
2. **`Idempotency-Key` é obrigatória.** Repetir a chave devolve a resposta gravada. Se não há resposta, porque o processo caiu, o turno continua do último checkpoint, sem repetir os nós concluídos. A mesma chave com outra mensagem é recusada (`idempotency_key_reused`).
3. **Uma trava por conversa, no Postgres,** vale para turnos e para retomadas de aprovação. Quem não a consegue recebe 409 `conversation_busy`, sem esperar. Ela some sozinha se o processo cair.
4. **A trava usa um pool de conexões separado.** Ela ocupa uma conexão durante todo o turno. Com um pool só, vários turnos tomariam todas as conexões e esperariam uns pelos outros.
5. **Enquanto houver aprovação sem retomada, mensagem nova é recusada.** Isso vale também para a decisão já gravada que ainda não foi aplicada, pois a mensagem recomeçaria o grafo e a decisão se perderia.
6. **A decisão gravada nunca vira erro.** Se a retomada falhar, a API responde 200 com `reply` nulo, e a reconciliação, que roda a cada 30 segundos, termina o trabalho.
7. **O SSE transmite passos, não texto parcial.** Recusas conhecidas antes do início saem como erro HTTP; depois dele, como evento `error`.
8. **O token identifica a pessoa, e o banco confirma.** Situação, papel e cliente são conferidos a cada requisição. Um token emitido antes de uma mudança deixa de valer.
9. **Inexistente e alheio dão o mesmo 404,** inclusive para um colega do mesmo cliente.
10. **O texto é mascarado antes de entrar no grafo,** e os erros de validação não devolvem o valor recebido.

## Diferenças em relação ao plano

- A tabela `conversations` não ganhou a coluna `status`: a situação é lida do checkpoint, para não haver duas versões dela.
- `pending_approval` traz também `payload_hash`, sem o qual não se decide, e um resumo em texto.
- Códigos novos: `idempotency_key_reused`, `method_not_allowed`, `internal_error` e `http_error`.

## Consequências

- No máximo 20 turnos simultâneos por processo. Além disso, 503 depois de 5 segundos.
- O cliente não é avisado quando um operador decide: precisa consultar `GET /v1/conversations/{id}`.
- O chat de terminal não usa a trava. Não convém usar a mesma conversa nele e na API ao mesmo tempo.
- Um reenvio com a mesma chave durante o turno recebe 409, e não o acompanhamento do turno em andamento.
- Não há limite de requisições por cliente. O orçamento por turno continua valendo.
- A autenticação é só para estudo: o token é emitido por script, sem senha e sem revogação.
