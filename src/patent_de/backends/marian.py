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


# English -> English rewrites applied before translation. This small model renders some
# patent wording wrongly in a consistent way; each rewrite swaps in a synonym it gets right.
_PRE_ALL = [
    (re.compile(r"\bFIGS\.\s*(?=\d)"), "Figures "),
    (re.compile(r"\bFIG\.\s*(?=\d)", re.I), "Figure "),
    (re.compile(r"\bdisposed\b(?!\s+of\b)"), "arranged"),       # else "entsorgt" (thrown away)
    # "comprising" must stay open-ended. The model writes "bestehend aus" (= consisting of,
    # a closed claim); "having" comes out as "mit" / "aufweist", which is open-ended.
    # Before a method step ("comprising receiving ...") use "including" (=> "umfasst"), also open-ended.
    (re.compile(r"\bcomprising(?=\s+(?:the\s+steps?\s+of\s+)?\w+ing\b)"), "including"),
    (re.compile(r"\bcomprises(?=\s+\w+ing\b)"), "includes"),
    (re.compile(r"\bcomprise(?=\s+\w+ing\b)"), "include"),
    (re.compile(r"\bcomprising\b"), "having"),
    (re.compile(r"\bcomprises\b"), "has"),
    (re.compile(r"\bcomprise\b"), "have"),
]
# "according to any one of the preceding claims" is routed through a placeholder claim
# number, because the model mangles the phrase but handles "according to claim N" reliably.
_ANY_PRECEDING = re.compile(
    r"\b(?:according to|of|as claimed in|as recited in|as defined in|in accordance with)\s+"
    r"any(?:\s+one)?\s+of\s+the\s+(?:preceding|previous|foregoing|above)\s+claims\b", re.I)
_PLACEHOLDER = "987"
_PRE_CLAIM = [
    # "The device of claim 1" -> "The device according to claim 1"  (=> "nach Anspruch 1")
    (re.compile(r"\b(?:of|as claimed in|as recited in|as defined in|as set forth in|in accordance with|as in)\s+"
                r"((?:any\s+(?:one\s+)?of\s+)?(?:the\s+)?(?:preceding\s+|previous\s+)?claims?\b)", re.I),
     r"according to \1"),
    (re.compile(r"\bsaid\s+(?=[a-z])"), "the "),
    (re.compile(r"(claims?\s+[\d\s,\-–]+(?:(?:or|and|to)\s+\d+\s*)?),?\s+further\s+comprising\b", re.I),
     r"\1, which further has"),
]
# "A device ..., [the device] comprising:" -> translate the head, then append the fixed form.
_PREAMBLE = re.compile(
    r"^(?P<head>.+?)(?:,\s+(?:the|said)\s+(?:[\w\-]+\s+){1,4}?(?:\(\d+\)\s+)?|,?\s+)"
    r"(?:comprising|including|which\s+comprises|comprises)\s*:?\s*$", re.I | re.S)


def pre_edit(text: str, kind: str) -> str:
    if kind == "claim":
        text = _ANY_PRECEDING.sub(f"according to claim {_PLACEHOLDER}", text)
    rules = (_PRE_CLAIM if kind == "claim" else []) + _PRE_ALL
    for rx, repl in rules:
        text = rx.sub(repl, text)
    return text


def post_piece(de: str) -> str:
    return re.sub(rf"\bAnspr\w*\s+{_PLACEHOLDER}\b", "einem der vorhergehenden Ansprüche", de)


_RUN = re.compile(r"(\S)\1{7,}|(?:[.\-_·…] ?){8,}")
_LOOP = re.compile(r"\b(\w{2,}(?:\W+\w+){0,3})(?:\W+\1\b){3,}", re.I)


def suspicious(src: str, de: str) -> str:
    """Why a translated piece looks invented or degenerate ('' if it looks fine)."""
    if not de.strip():
        return "empty output"
    if _RUN.search(de) and not _RUN.search(src):
        return "repeated characters"
    if _LOOP.search(de) and not _LOOP.search(src):
        return "repeated words"
    if len(de) > 2.5 * len(src) + 30:
        return "output much longer than the source"
    if len(src) > 80 and len(de) < 0.3 * len(src):
        return "output much shorter than the source"
    return ""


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
        self.last_flags: dict[int, str] = {}

    def _n_tokens(self, text: str) -> int:
        return len(self.tok(text, add_special_tokens=False).input_ids)

    def _translate_pieces(self, pieces: list[str], **gen) -> list[str]:
        gen = gen or {"num_beams": 4}
        out: list[str] = [""] * len(pieces)
        order = sorted(range(len(pieces)), key=lambda i: len(pieces[i]))  # batch similar lengths
        for s in range(0, len(order), self.batch_size):
            idx = order[s : s + self.batch_size]
            enc = self.tok([pieces[i] for i in idx], return_tensors="pt", padding=True, truncation=True, max_length=512)
            enc = {k: v.to(self.device) for k, v in enc.items()}
            with self.torch.inference_mode():
                generated = self.model.generate(**enc, max_length=512, **gen)
            for i, txt in zip(idx, self.tok.batch_decode(generated, skip_special_tokens=True)):
                out[i] = txt.strip()
        return out

    def _checked(self, pieces: list[str]) -> tuple[list[str], dict[int, str]]:
        """Translate, then re-do any piece whose output looks invented or degenerate.

        Small NMT models occasionally answer an odd input with a fluent but unrelated
        sentence, endless dots, or a loop. Such output is retried with a different
        decoding; if it is still bad the SOURCE text is kept and the piece is flagged,
        because untranslated English is visible to a reviewer and invented German is not.
        """
        out = self._translate_pieces(pieces)
        bad = {i: r for i, (src, de) in enumerate(zip(pieces, out)) if (r := suspicious(src, de))}
        if bad:
            idx = list(bad)
            retry = self._translate_pieces([pieces[i] for i in idx], num_beams=1, repetition_penalty=1.3)
            for i, de in zip(idx, retry):
                reason = suspicious(pieces[i], de)
                if reason:
                    out[i] = pieces[i]
                    bad[i] = f"not translated ({reason}) - left in English"
                else:
                    out[i] = de
                    del bad[i]
        return out, bad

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
        suffix: dict[int, str] = {}
        for i, piece in enumerate(pieces):
            key = re.sub(r"\s+", " ", piece).strip().lower()
            if key in FIXED_PHRASES:
                out[i] = FIXED_PHRASES[key]
            elif not re.search(r"[A-Za-z]{2,}", piece):
                out[i] = piece
            elif kind == "claim" and (m := _PREAMBLE.match(piece)):
                pieces[i], suffix[i] = m.group("head"), ", umfassend:"
        todo = [i for i, o in enumerate(out) if o is None]
        translated, bad = self._checked([pre_edit(pieces[i], kind) for i in todo])
        for i, de in zip(todo, translated):
            de = post_piece(de)
            out[i] = de.rstrip(" ,:;") + suffix[i] if i in suffix else de
        # flags for the caller: index of the input text -> what went wrong
        self.last_flags = {}
        for t_idx, spans in enumerate(layout):
            reasons = {bad[k] for k, i in enumerate(todo) if k in bad and spans[0][0] <= i < spans[-1][1]}
            if reasons:
                self.last_flags[t_idx] = "; ".join(sorted(reasons))
        return ["\n".join(" ".join(out[a:b]) for a, b in spans) for spans in layout]
