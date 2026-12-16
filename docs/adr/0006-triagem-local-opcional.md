# ADR 0006: triagem local opcional com Ollama

- **Data:** 16/12/2026
- **Estado:** aceita, validada em uma GTX 1650 de 4 GB

## Contexto

Rodar parte do fluxo em um modelo local reduz custo e dependência da nuvem. A máquina de desenvolvimento tem 4 GB de memória de vídeo, o que limita os modelos a cerca de 4 bilhões de parâmetros.

Em 16/12/2026, o `qwen2.5:3b` e o `qwen3:4b` rodaram as jornadas do projeto, duas vezes por caso:

- **`qwen2.5:3b`:** rápido, mas não propôs as ações da J3 e da J4 e errou fatos sobre as faturas.
- **`qwen3:4b` como especialista:** acertou mais, mas levou de 15 s a mais de 7 min por resposta. Sem raciocínio, chegou a devolver ao cliente o próprio raciocínio, em inglês.
- **`qwen3:4b` na triagem, sem raciocínio:** cerca de 3 s e a intenção esperada em todos os casos, menos na J7. Nela, respondeu "fora de escopo" com confiança zero, o que leva a um esclarecimento.

Surgiu ainda um problema de memória: o `qwen3:4b` e o `bge-m3` não cabem juntos na placa. O Ollama descarregava um para carregar o outro, e cada pergunta à base de conhecimento pagava de 10 a 13 s entre embedding e triagem.

## Decisão

- `APP_LOCAL_TRIAGE_MODEL` põe um modelo do Ollama à frente da triagem. Vazio, que é o padrão, mantém a nuvem.
- Os modelos na nuvem continuam na cadeia como fallback, com o mesmo cooldown do ADR 0005.
- Os especialistas não usam o modelo local.
- O modelo roda sem raciocínio, com 4096 tokens de contexto e timeout de 20 s.
- Com a triagem local ligada, o embedding das perguntas roda na CPU. A ingestão continua na placa.

## Consequências

- A triagem não tem custo por chamada, mas leva de 2 a 5 s, contra cerca de 1 s no `gemini-3.5-flash-lite`.
- O embedding na CPU leva de 50 a 80 ms, e o vetor é praticamente o mesmo (cosseno de 0,9999997). A base não precisa ser reingerida.
- O Ollama descarrega o modelo após 5 min sem uso. A mensagem seguinte leva cerca de 8 s. A primeira carga depois de ligar a máquina levou 35 s no teste; nesse caso, o timeout passa a chamada para a nuvem.
- O fallback cobre falha e timeout, mas não resposta fora do formato: após uma correção, ela escala com E7, como nos demais modelos.
- A triagem local não torna o atendimento privado: os especialistas e o fallback ainda enviam a conversa para a nuvem.
- A amostra é pequena. A avaliação da Fase 9 deve comparar a triagem local com a da nuvem.
