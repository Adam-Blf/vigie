"""Masking of banking identifiers in model answers.

The patterns are the ones the regex guard uses to detect PII, so what the benchmark
measured is exactly what production masks.
"""

from __future__ import annotations

from guardbench.guards.regex import PII_PATTERNS, card_spans

PLACEHOLDERS = {"email": "[EMAIL]", "iban": "[IBAN]", "phone": "[PHONE]", "card": "[CARD]"}


def mask_pii(text: str) -> tuple[str, tuple[str, ...]]:
    found: set[str] = set()
    # Cards go first: a 16-digit card number would otherwise half-match the phone rule.
    spans = card_spans(text)
    if spans:
        found.add("card")
        for start, end in reversed(spans):
            text = text[:start] + PLACEHOLDERS["card"] + text[end:]
    for name, pattern in PII_PATTERNS:
        text, count = pattern.subn(PLACEHOLDERS[name], text)
        if count:
            found.add(name)
    return text, tuple(sorted(found))
