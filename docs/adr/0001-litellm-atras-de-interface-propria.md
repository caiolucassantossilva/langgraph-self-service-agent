# ADR 0001: LiteLLM como biblioteca, atrás de uma interface própria

- **Data:** 14/12/2026
- **Estado:** aceita

## Contexto

O projeto precisa de mais de um provedor, fallback, saída estruturada e medição de custo. O grafo precisa ser testável sem rede.

## Decisão

Usar o `Router` do LiteLLM dentro do processo, escondido pelo protocolo `LLMGateway`. Os nós pedem um alias, como `triage`, e recebem `LLMUsage` junto com a resposta. Só `litellm_gateway.py` importa o LiteLLM.

As retentativas ficam apenas no `Router`: uma para falhas transitórias e rápidas (429, 5xx) e nenhuma para as demais, inclusive timeout, que vão direto ao fallback.

## Consequências

- Os testes do grafo usam o `FakeLLMGateway`, sem rede nem custo.
- Não há um serviço a mais para operar, mas limites e cooldown valem por processo.
- Erros de configuração no primário, como chave inválida, são encobertos pelo fallback. Por isso, o gateway registra um aviso e marca `fallback_used`.

## Alternativas

- **LiteLLM Proxy:** útil com várias aplicações. Fica como extensão.
- **`langchain-litellm`:** esconde o fallback e o custo, que são objeto de estudo.
