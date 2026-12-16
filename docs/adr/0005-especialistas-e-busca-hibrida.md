# ADR 0005: especialistas, busca híbrida e cooldown de modelos

- **Data:** 15/12/2026
- **Estado:** aceita, implementada na Fase 4

## Contexto

A Fase 4 troca os especialistas provisórios por agentes reais. Era preciso decidir:

- como o especialista de conhecimento usa a base;
- como os especialistas de faturas e de acessos chegam a um `SpecialistResult`;
- como a busca decide se encontrou evidência;
- onde ficam as tabelas da base.

O teste com o modelo real mostrou um quinto problema. O `gemini-3.8-flash`, primário do especialista no Gemini, passou o dia respondendo 503 ("high demand") ou travando até o timeout de 30 s. Cada chamada esperava o timeout inteiro antes de cair no fallback.

## Decisão

1. **O conhecimento busca primeiro e chama o modelo uma vez.** Antes do modelo, o código busca na base e consulta a página de status. O modelo recebe os trechos numerados e devolve um `KnowledgeDraft` (`grounded`, `answer`, `sources`). Só números de trechos apresentados viram `Citation`. Sem citação válida, ou com `grounded` falso, o resultado é `CannotResolve(no_evidence)`, que escala com E5. Sem trecho acima do corte de evidência, o modelo nem é chamado.

2. **Faturas e acessos são subgrafos com laço de ferramentas.** O laço é `call_model` → `run_tools` → `call_model`, com no máximo 6 chamadas ao modelo. O histórico do laço fica no estado do subgrafo; para o grafo principal só voltam o resultado e o uso do modelo. O laço termina de três formas:
   - o modelo responde em texto, e o resultado é um `Answer`;
   - o modelo chama uma ferramenta terminal: `ask_customer` gera um `NeedsInfo`, e `propose_<ação>` gera um `Proposes`;
   - um limite é atingido, e o resultado é um `CannotResolve`.

3. **As ferramentas propostas são geradas a partir dos contratos das ações.** Os esquemas usam só o subconjunto de JSON Schema que os dois provedores aceitam. O tipo da ação vem do nome da ferramenta, nunca dos argumentos. Argumento inválido volta ao modelo como erro de ferramenta, para ele corrigir.

4. **Nenhuma ferramenta recebe o cliente.** O `tenant_id` vem do contexto do grafo (J7). Fatura de outro cliente e fatura inexistente têm a mesma resposta.

5. **Busca híbrida com corte pelo vetor.**
   - A busca textual troca o E do `plainto_tsquery` por OU e usa uma configuração em português sem acentos. A busca vetorial usa a distância de cosseno.
   - As duas listas são combinadas por Reciprocal Rank Fusion (k = 60).
   - Um trecho só conta como evidência com similaridade de pelo menos 0,55. Se o modelo de embeddings estiver fora, a busca textual decide sozinha.

6. **A base fica num metadata próprio.** As tabelas `kb_*` não têm `tenant_id`, porque a base é do produto e vale para todos os clientes. Ficam fora do seed, que apaga e recria os dados de domínio. A ingestão é idempotente: só reprocessa artigos cujo texto ou modelo de embeddings mudou.

7. **Cooldown só para modelos que têm um fallback depois.**
   - A primeira falha por timeout, 503, 502, chave inválida ou modelo inexistente tira o modelo da rota por 60 s. Para 429 e 500 vale uma retentativa antes do cooldown.
   - O último modelo da cadeia nunca entra em cooldown. Senão, uma falha dele deixaria o alias inteiro indisponível por um minuto.

## Calibração do corte de evidência

Medida em 15/12/2026 com o `bge-m3`, sobre os 27 artigos (77 trechos):

| Pergunta | Melhor similaridade | Esperado |
|---|---|---|
| Fechamento fiscal, extrato bancário, cadastro de caminhão | 0,67 a 0,72 | Responder |
| Nota rejeitada, NX-4021, férias, usuário bloqueado, lentidão | 0,56 a 0,66 | Responder |
| Integração com Mercado Livre | 0,54 | Sem evidência |
| CT-e de transporte | 0,52 | Sem evidência |
| Previsão do tempo, bolo de cenoura, app para iPhone | 0,36 a 0,40 | Sem evidência |

Quase todas as perguntas fora da base casaram também na busca textual com OU. Por isso o texto só ajuda a ordenar e não serve para aceitar um trecho. A margem entre 0,54 e 0,56 é estreita. O modelo serve de segunda barreira, pelo `grounded`, e o dataset da Fase 9 deve recalibrar o corte.

## Consequências

- O conhecimento custa uma chamada por pergunta e não depende de o modelo decidir procurar. Em troca, não refaz a busca com outras palavras quando a primeira falha.
- Até a Fase 6, toda proposta vai para um humano (E3), que recebe a proposta completa no handoff.
- Um teste estrutural garante que nenhum parâmetro de ferramenta fala de cliente ou de empresa.
- Os testes de integração usam embeddings falsos, derivados das palavras, e por isso rodam no CI sem o Ollama. O corte calibrado vale só para o `bge-m3`.
- Com o cooldown, quando o primário do especialista está fora, só a primeira chamada espera o timeout. Nos testes com o Gemini, as chamadas seguintes caíram de cerca de 31 s para cerca de 1 s.
