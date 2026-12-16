"""Limites de um turno de conversa."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TurnLimits:
    # Orçamento por turno (§10), verificado antes de cada chamada ao modelo.
    max_cost_usd: float = 0.10
    max_llm_calls: int = 12
    max_input_chars: int = 4000
    # Esclarecimentos seguidos antes de escalar (E4).
    max_clarifications: int = 2
    # Abaixo disso a triagem é tratada como incerta. A calibrar na Fase 9.
    confidence_threshold: float = 0.6
    # Mensagens recentes enviadas à triagem e aos especialistas. Ao chegar aqui, ou ao
    # passar dos tokens (estimados), as antigas viram resumo e ficam só as últimas.
    history_messages: int = 12
    max_history_tokens: int = 1500
    history_keep_recent: int = 4
    max_summary_chars: int = 1500
    # Dúvidas já respondidas lembradas em outra conversa.
    max_resolved_issues: int = 3
    # Chamadas ao modelo dentro do laço de ferramentas de um especialista (E8 ao passar).
    max_agent_steps: int = 6
    # Trechos da base enviados ao especialista de conhecimento.
    kb_results: int = 5

    def allows_llm_call(self, *, cost_usd: float, calls: int) -> bool:
        """Custo desconhecido entra como zero aqui; o limite de chamadas segue valendo."""
        return calls < self.max_llm_calls and cost_usd < self.max_cost_usd
