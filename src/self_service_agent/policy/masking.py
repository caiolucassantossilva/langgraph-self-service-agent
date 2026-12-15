"""Mascaramento de segredos e dados pessoais antes de o texto chegar a um modelo.

É uma defesa por padrões, não uma garantia: reduz o que sai para o provedor e para os
logs, mas não reconhece dado pessoal escrito por extenso.
"""

import re
from dataclasses import dataclass
from typing import Literal

MaskKind = Literal["secret", "jwt", "email", "card", "cnpj", "cpf", "phone"]

# A ordem importa: padrões mais longos antes dos que poderiam casar com parte deles.
_PATTERNS: tuple[tuple[MaskKind, re.Pattern[str]], ...] = (
    # Valor depois de "senha:", "token=" etc. O rótulo fica, o valor sai.
    (
        "secret",
        re.compile(r"(?i)\b(senha|password|token|api[_ -]?key|secret)(\s*[:=]\s*)\S+"),
    ),
    ("secret", re.compile(r"\b(?:sk-(?:ant-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,})")),
    ("jwt", re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("card", re.compile(r"\b\d{4}(?:[ -]?\d{4}){2}[ -]?\d{1,7}\b")),
    ("cnpj", re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")),
    ("cpf", re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")),
    ("phone", re.compile(r"(?:\(\d{2}\)\s?|\b\d{2}\s)?\b9?\d{4}-\d{4}\b")),
)


@dataclass(frozen=True)
class MaskedText:
    text: str
    kinds: frozenset[MaskKind]


def mask_sensitive(text: str) -> MaskedText:
    found: set[MaskKind] = set()
    for kind, pattern in _PATTERNS:

        def replace(match: re.Match[str], kind: MaskKind = kind) -> str:
            found.add(kind)
            if kind == "secret" and match.lastindex:  # mantém "senha: "
                return f"{match.group(1)}{match.group(2)}[{kind.upper()}]"
            return f"[{kind.upper()}]"

        text = pattern.sub(replace, text)
    return MaskedText(text, frozenset(found))
