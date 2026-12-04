"""Sentence / clause splitting for patent prose. Patent sentences are long and
claims are a single sentence, so NMT models need them cut into clauses."""

from __future__ import annotations

import re

# Abbreviations whose trailing period does not end a sentence.
_ABBREV = re.compile(
    r"(?:\b(?:FIGS?|Figs?|Nos?|etc|vs|approx|Pat|Ser|Inc|Corp|Ltd|Co|al|cf|ca|Dr|Mr|Ms|St|vol|pp?)|e\.g|i\.e|U\.S)\.$"
)
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[(\"“])")
_CLAUSE_END = re.compile(r"(?<=[;:])\s+")


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for piece in _SENT_END.split(text):
        piece = piece.strip()
        if not piece:
            continue
        if out and _ABBREV.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return out


def split_clauses(text: str) -> list[str]:
    """Split on sentence ends, then on ';' and ':' (claim clause boundaries)."""
    out: list[str] = []
    for s in split_sentences(text):
        out.extend(c.strip() for c in _CLAUSE_END.split(s) if c.strip())
    return out


def split_long(text: str, n_tokens, max_tokens: int) -> list[str]:
    """Greedily cut an over-long clause at commas so each piece fits the model."""
    if n_tokens(text) <= max_tokens:
        return [text]
    parts = re.split(r"(?<=,)\s+", text)
    if len(parts) == 1:
        parts = text.split(" ")
    out, cur = [], ""
    for part in parts:
        cand = f"{cur} {part}".strip()
        if cur and n_tokens(cand) > max_tokens:
            out.append(cur)
            cur = part
        else:
            cur = cand
    if cur:
        out.append(cur)
    return out
