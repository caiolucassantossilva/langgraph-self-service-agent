from self_service_agent.policy.limits import TurnLimits


def test_budget_allows_calls_until_either_limit() -> None:
    limits = TurnLimits(max_cost_usd=0.10, max_llm_calls=2)
    assert limits.allows_llm_call(cost_usd=0.09, calls=1)
    assert not limits.allows_llm_call(cost_usd=0.09, calls=2)
    assert not limits.allows_llm_call(cost_usd=0.10, calls=0)
