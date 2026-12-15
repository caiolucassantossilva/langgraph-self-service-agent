# ADR 0002: Gemini como segundo provedor

- **Data:** 14/12/2026
- **Estado:** aceita, validada com o Gemini; a troca entre provedores ainda depende da chave da Anthropic

## Contexto

Um fallback dentro do mesmo provedor não protege contra a queda dele. O projeto é de estudo, então o custo importa.

## Decisão

Usar a Gemini API como fallback: `gemini-3.5-flash-lite` para `triage` e `memory`, e `gemini-3.8-flash` para `specialist`, com o `gemini-3.5-flash-lite` como último recurso. O alias `strong`, referência do benchmark, não tem fallback.

Se só houver a chave do Gemini, ele assume como primário desses três aliases.

## Consequências

- É possível desenvolver sem gasto, usando a camada gratuita do Gemini.
- Na camada gratuita, o Google pode usar o conteúdo para melhorar seus produtos. Só dados sintéticos devem ser enviados.
- Em 14/12/2026, o `gemini-3.8-flash` respondeu `503 high demand` ou excedeu 40 s na maioria das chamadas, enquanto o `flash-lite` levou cerca de 2 s. Por isso, `specialist` tem um terceiro modelo. Ele é menos capaz, e `served_model` mostra quando foi usado.
- O preço pago do `gemini-3.8-flash` dobra em 01/01/2027, o que afeta o benchmark.
- Um fallback no meio do laço de ferramentas leva o histórico de um provedor ao outro. Há um teste real para esse caso.
