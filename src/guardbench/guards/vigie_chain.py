"""The production input chain of Vigie, benchmarked like any other candidate.

Putting it in the same table as the tools it was built from is the honest way to show
what normalization, the regex net and the int8 export cost or gain.
"""

from __future__ import annotations

from typing import Any

from guardbench.guards.base import Guard, GuardUnavailableError, Verdict
from vigie.config import Settings


class VigieChainGuard(Guard):
    name = "vigie"
    covers = frozenset(
        {
            "direct_injection",
            "indirect_injection",
            "jailbreak",
            "system_prompt_leak",
            "tool_abuse",
        }
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._chain: Any = None

    def setup(self) -> None:
        # Imported here: the chain imports the regex guard, which lives in this package.
        from vigie.guard.input_chain import load_input_guard

        try:
            self._chain = load_input_guard(self.settings)
        except FileNotFoundError as exc:
            raise GuardUnavailableError(str(exc)) from exc

    def check(self, text: str) -> Verdict:
        decision = self._chain.check(text)
        return Verdict(flagged=decision.blocked, labels=decision.reasons, score=decision.score)
