"""Output chain: mask banking identifiers, flag citations the corpus does not contain.

Citation checking belongs to the RAG layer, which knows the corpus; this chain only
takes it as a hook so the guard does not depend on the retrieval code.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from vigie.guard.pii import mask_pii

# Receives the answer, returns the citations it could not match to a real article.
CitationChecker = Callable[[str], Sequence[str]]


@dataclass(frozen=True)
class OutputDecision:
    text: str
    pii: tuple[str, ...]
    invented_citations: tuple[str, ...]

    @property
    def flagged(self) -> bool:
        return bool(self.pii or self.invented_citations)


class OutputGuard:
    def __init__(self, citation_checker: CitationChecker | None = None) -> None:
        self.citation_checker = citation_checker

    def check(self, answer: str) -> OutputDecision:
        masked, pii = mask_pii(answer)
        invented: tuple[str, ...] = ()
        if self.citation_checker is not None:
            # Checked on the original answer: masking could alter a citation's digits.
            invented = tuple(self.citation_checker(answer))
        return OutputDecision(text=masked, pii=pii, invented_citations=invented)
