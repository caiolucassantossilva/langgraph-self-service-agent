# ADR 0004: histórico em JSON e rota decidida no nó

- **Data:** 15/12/2026
- **Estado:** aceita, implementada na Fase 3

## Contexto

O plano previa `messages: Annotated[list[AnyMessage], add_messages]`, o padrão do LangGraph. Mas o `add_messages` converte dicionários em objetos do `langchain_core`, o que contraria a D6 (estado só com tipos JSON). Além disso, o `LLMGateway` já trabalha com mensagens no formato da OpenAI, então haveria conversão nos dois sentidos.

Também era preciso escolher onde ficam as decisões de rota. Uma função de aresta condicional pode decidir sozinha, mas o que ela decide não fica gravado no checkpoint.

## Decisão

1. **Histórico como lista de dicionários** `{"role", "content"}`, com o redutor `operator.add`. As mensagens do usuário entram já mascaradas, pelo `guard_input`.
2. **A rota é decidida dentro do nó**, por funções puras em `graph/routing.py`, e gravada em `route` (e em `escalation`, quando houver). Todas as arestas condicionais usam a mesma função, `follow_route`, que só lê `route`.
3. **Os campos do turno são zerados** por `load_context`, a partir de `TURN_DEFAULTS`, no início de cada turno.

## Consequências

- O checkpoint não depende de nenhuma classe Python, e um teste confirma que o estado inteiro passa por `json.dumps`.
- A decisão aparece no checkpoint e no stream de atualizações, o que ajuda a depurar e a avaliar (Fase 9).
- As regras de rota são testadas sem montar o grafo.
- Perde-se o que o `add_messages` faz além de concatenar: substituir uma mensagem pelo ID e remover com `RemoveMessage`. A compactação do histórico (Fase 5) vai trabalhar com um resumo separado, sem editar a lista.
- Um teste de mutação confirmou o item 3: sem o reset, o teste de isolamento entre turnos falha.
