"""CPU-friendly NMT backend (Helsinki-NLP OPUS-MT, MarianMT). Runs fully locally.

Small enough (~75M params, ~300 MB) for an old laptop; no GPU needed.
"""

from __future__ import annotations

import os

from ..split import split_clauses, split_long, split_sentences

DEFAULT_MODEL = os.environ.get("PATENT_DE_MARIAN_MODEL", "Helsinki-NLP/opus-mt-en-de")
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
        splitter = split_clauses if kind == "claim" else split_sentences
        pieces: list[str] = []
        spans: list[tuple[int, int]] = []
        for t in texts:
            start = len(pieces)
            for clause in splitter(t) or [t]:
                pieces.extend(split_long(clause, self._n_tokens, MAX_SRC_TOKENS))
            spans.append((start, len(pieces)))
        translated = self._translate_pieces(pieces)
        return [" ".join(translated[a:b]) for a, b in spans]
