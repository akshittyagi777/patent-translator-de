"""CPU-friendly NMT backend (Helsinki-NLP OPUS-MT, MarianMT). Runs fully locally.

Small enough (~75M params, ~300 MB) for an old laptop; no GPU needed.
"""

from __future__ import annotations

import os
import re

from ..split import split_clauses, split_long, split_sentences

DEFAULT_MODEL = os.environ.get("PATENT_DE_MARIAN_MODEL", "Helsinki-NLP/opus-mt-en-de")
# Claim connectives with one fixed German form. Matched only when they are a whole clause.
FIXED_PHRASES = {
    "characterised in that": "dadurch gekennzeichnet, dass",
    "characterized in that": "dadurch gekennzeichnet, dass",
    "characterised in that:": "dadurch gekennzeichnet, dass",
    "characterized in that:": "dadurch gekennzeichnet, dass",
    "comprising:": "umfassend:",
    "wherein:": "wobei:",
    "and": "und",
    "or": "oder",
}
MAX_SRC_TOKENS = 200  # keep clauses short; Marian quality degrades on very long inputs


class MarianBackend:
    name = "marian"

    def __init__(self, model: str = DEFAULT_MODEL, device: str | None = None, batch_size: int = 8):
        import torch
        from transformers import MarianMTModel, MarianTokenizer

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.tok = MarianTokenizer.from_pretrained(model)
        self.model = MarianMTModel.from_pretrained(model).to(self.device).eval()
        self.batch_size = batch_size
        self.model_name = model

    def _n_tokens(self, text: str) -> int:
        return len(self.tok(text, add_special_tokens=False).input_ids)

    def _translate_pieces(self, pieces: list[str]) -> list[str]:
        out: list[str] = [""] * len(pieces)
        order = sorted(range(len(pieces)), key=lambda i: len(pieces[i]))  # batch similar lengths
        for s in range(0, len(order), self.batch_size):
            idx = order[s : s + self.batch_size]
            enc = self.tok([pieces[i] for i in idx], return_tensors="pt", padding=True, truncation=True, max_length=512)
            enc = {k: v.to(self.device) for k, v in enc.items()}
            with self.torch.inference_mode():
                gen = self.model.generate(**enc, num_beams=4, max_length=512)
            for i, txt in zip(idx, self.tok.batch_decode(gen, skip_special_tokens=True)):
                out[i] = txt.strip()
        return out

    def translate(self, texts: list[str], kind: str = "description") -> list[str]:
        """Each text may contain newlines (claim layout); they are preserved."""
        splitter = split_clauses if kind == "claim" else split_sentences
        pieces: list[str] = []
        layout: list[list[tuple[int, int]]] = []  # per text: one (start, end) span per line
        for t in texts:
            spans = []
            for line in t.split("\n"):
                start = len(pieces)
                for clause in splitter(line) or [line]:
                    pieces.extend(split_long(clause, self._n_tokens, MAX_SRC_TOKENS))
                spans.append((start, len(pieces)))
            layout.append(spans)

        # Never send to the model: fixed claim phrases, and pieces with no words in them
        # (a bare "2." or "(3);" makes small NMT models invent unrelated sentences).
        out: list[str | None] = [None] * len(pieces)
        for i, piece in enumerate(pieces):
            key = re.sub(r"\s+", " ", piece).strip().lower()
            if key in FIXED_PHRASES:
                out[i] = FIXED_PHRASES[key]
            elif not re.search(r"[A-Za-z]{2,}", piece):
                out[i] = piece
        todo = [i for i, o in enumerate(out) if o is None]
        for i, de in zip(todo, self._translate_pieces([pieces[i] for i in todo])):
            out[i] = de
        return ["\n".join(" ".join(out[a:b]) for a, b in spans) for spans in layout]
