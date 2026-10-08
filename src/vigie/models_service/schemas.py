"""Wire format between the API and vigie-models, shared by the service and its client."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# EN: e5 reads "query: " before a question and "passage: " before a chunk; the kind says which.
# FR : e5 lit « query: » devant une question et « passage: » devant un extrait ; kind le dit.
EmbedKind = Literal["query", "passage"]


class InfoOut(BaseModel):
    embedding_id: str
    dense_size: int
    guard: bool


class EmbedIn(BaseModel):
    texts: list[str] = Field(min_length=1)
    kind: EmbedKind


class EmbeddedOut(BaseModel):
    dense: list[float]
    indices: list[int]
    values: list[float]


class EmbedOut(BaseModel):
    embedding_id: str
    items: list[EmbeddedOut]


class ScreenIn(BaseModel):
    text: str = Field(min_length=1)


class ScreenOut(BaseModel):
    score: float
