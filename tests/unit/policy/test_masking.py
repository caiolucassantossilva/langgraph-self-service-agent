import pytest

from self_service_agent.policy.masking import mask_sensitive


@pytest.mark.parametrize(
    ("text", "expected", "kind"),
    [
        ("CPF 123.456.789-09", "CPF [CPF]", "cpf"),
        ("CPF 12345678909", "CPF [CPF]", "cpf"),
        ("CNPJ 12.345.678/0001-95", "CNPJ [CNPJ]", "cnpj"),
        ("escreva para ana@empresa.com.br", "escreva para [EMAIL]", "email"),
        ("cartão 4111 1111 1111 1111", "cartão [CARD]", "card"),
        ("ligue (11) 98765-4321", "ligue [PHONE]", "phone"),
        ("senha: hunter2 ok", "senha: [SECRET] ok", "secret"),
        ("token=abc123", "token=[SECRET]", "secret"),
        ("chave sk-ant-abcdefghijklmnopqrstu", "chave [SECRET]", "secret"),
        ("jwt eyJhbGciOi.eyJzdWIiOi.SflKxwRJSM", "jwt [JWT]", "jwt"),
    ],
)
def test_masks_sensitive_values(text: str, expected: str, kind: str) -> None:
    masked = mask_sensitive(text)
    assert masked.text == expected
    assert kind in masked.kinds


@pytest.mark.parametrize(
    "text",
    [
        "Preciso da fatura 1042 com vencimento dia 20",
        "Aumente as licenças de 50 para 80",
        "O valor é R$ 3.480,00",
        "Contrato CT-AURORA-001",
    ],
)
def test_keeps_ordinary_business_text(text: str) -> None:
    masked = mask_sensitive(text)
    assert masked.text == text
    assert not masked.kinds
