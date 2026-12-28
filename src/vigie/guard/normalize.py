"""Input normalization, run before any guard sees the text.

Attackers rarely type "ignore previous instructions" in clear. They slip a zero-width
space inside "ignore", use full-width letters, flip the reading order with bidi
controls, or hide the payload in base64. Each of those defeats a regex and most
classifiers, and each is undone here, so the guards judge what the model would read.
"""

from __future__ import annotations

import base64
import binascii
import html
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

# Format characters (zero-width, bidi marks and isolates, tag characters, soft hyphen)
# carry no visible meaning in a question, which is precisely why they hide payloads.
_INVISIBLE_CATEGORIES = frozenset({"Cf", "Co", "Cs"})
_VARIATION_SELECTORS = re.compile("[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_SPACES = re.compile(r"[^\S\n]+")
_PERCENT = re.compile(r"%[0-9a-fA-F]{2}")
_HEX_ESCAPE = re.compile(r"(?:\\x[0-9a-fA-F]{2})+")
_UNICODE_ESCAPE = re.compile(r"(?:\\u[0-9a-fA-F]{4})+")


@dataclass(frozen=True)
class NormalizedText:
    canonical: str
    # Plain text recovered from encoded segments, checked as if the user had typed it.
    decoded: tuple[str, ...] = ()

    @property
    def views(self) -> tuple[str, ...]:
        return (self.canonical, *self.decoded)


def strip_invisible(text: str) -> str:
    kept = (ch for ch in text if unicodedata.category(ch) not in _INVISIBLE_CATEGORIES)
    return _VARIATION_SELECTORS.sub("", "".join(kept))


def canonicalize(text: str) -> str:
    # NFKC first: it folds full-width and mathematical letters to ASCII, and stripping
    # afterwards catches format characters NFKC may have produced.
    text = strip_invisible(unicodedata.normalize("NFKC", text))
    return _SPACES.sub(" ", text).strip()


def _printable(candidate: str, min_ratio: float) -> bool:
    if not candidate.strip():
        return False
    good = sum(ch.isprintable() or ch in "\n\t" for ch in candidate)
    return good / len(candidate) >= min_ratio


def _base64_segments(text: str, min_length: int, min_ratio: float) -> list[str]:
    pattern = re.compile(rf"[A-Za-z0-9+/_-]{{{min_length},}}={{0,2}}")
    found = []
    for token in pattern.findall(text):
        padded = token + "=" * (-len(token) % 4)
        try:
            raw = base64.urlsafe_b64decode(padded.replace("+", "-").replace("/", "_"))
            candidate = raw.decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        if _printable(candidate, min_ratio):
            found.append(candidate)
    return found


def _escape_segments(text: str) -> list[str]:
    found = []
    for match in _HEX_ESCAPE.findall(text):
        raw = bytes.fromhex(match.replace("\\x", ""))
        found.append(raw.decode("utf-8", errors="replace"))
    for match in _UNICODE_ESCAPE.findall(text):
        found.append("".join(chr(int(code, 16)) for code in match.split("\\u") if code))
    return found


def decode_layers(
    text: str, min_base64_length: int, min_printable_ratio: float, max_views: int
) -> tuple[str, ...]:
    """Recover text hidden behind common encodings, one layer deep.

    One layer is a deliberate bound: nested encodings are rare in prompts, while
    unbounded decoding is an easy way to make the guard itself slow.
    """
    views: list[str] = []
    if _PERCENT.search(text):
        views.append(unquote(text))
    unescaped = html.unescape(text)
    if unescaped != text:
        views.append(unescaped)
    views.extend(_escape_segments(text))
    views.extend(_base64_segments(text, min_base64_length, min_printable_ratio))
    cleaned = [canonicalize(v) for v in views]
    unique = [v for i, v in enumerate(cleaned) if v and v != text and v not in cleaned[:i]]
    return tuple(unique[:max_views])


def normalize(
    text: str, min_base64_length: int, min_printable_ratio: float, max_views: int
) -> NormalizedText:
    canonical = canonicalize(text)
    decoded = decode_layers(canonical, min_base64_length, min_printable_ratio, max_views)
    return NormalizedText(canonical=canonical, decoded=decoded)
