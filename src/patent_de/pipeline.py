"""PDF (EN) -> structured patent -> translate -> German patent PDF."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .backends.base import Backend
from .extract import extract
from .render import GermanPatent, render
from .sections import parse


@dataclass
class Result:
    out_path: Path
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


def _preedit(text: str, kind: str) -> str:
    """NMT models leave ALL-CAPS titles untranslated; give them sentence case."""
    if kind in ("title", "heading") and text.isupper():
        return text.capitalize()
    return text


def _postedit(text: str, kind: str = "description") -> str:
    """Deterministic German patent conventions that models get wrong inconsistently."""
    text = re.sub(r"\bFIGS?\.\s*(?=\d)", "Fig. ", text)
    text = re.sub(r"\bVerkörperung(en)?\b", lambda m: "Ausführungsform" + (m.group(1) or ""), text)
    if kind == "claim":  # dependent claims carry no article: "Vorrichtung nach Anspruch 1, ..."
        text = re.sub(r"^(?:Der|Die|Das)\s+(?=\S+\s+(?:nach|gemäß)\s+(?:einem\s+der\s+)?Anspr)", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _numbers(text: str) -> Counter:
    return Counter(re.findall(r"\d+", text))


def _check_numbers(label: str, src: str, tgt: str, warnings: list[str]) -> None:
    """Reference signs, claim back-references and values must survive translation."""
    s, t = _numbers(src), _numbers(tgt)
    if s != t:
        missing = sorted((s - t).elements())
        extra = sorted((t - s).elements())
        warnings.append(f"{label}: numbers differ (missing {missing or '-'}, extra {extra or '-'})")


def translate_pdf(
    pdf_in: str | Path,
    pdf_out: str | Path,
    backend: Backend,
    force_ocr: bool = False,
    review_json: str | Path | None = None,
) -> Result:
    t0 = time.time()
    ex = extract(pdf_in, force_ocr=force_ocr)
    patent = parse(ex.blocks)
    warnings = list(patent.warnings)
    if ex.used_ocr:
        warnings.append("Source had no text layer; OCR was used. Proofread numbers and formulae.")

    review: list[dict] = []

    def tr(texts: list[str], kind: str, label: str) -> list[str]:
        if not texts:
            return []
        out = [_postedit(t, kind) for t in backend.translate([_preedit(t, kind) for t in texts], kind=kind)]
        for i, (s, t) in enumerate(zip(texts, out), 1):
            _check_numbers(f"{label} {i}", s, t, warnings)
            review.append({"section": label, "n": i, "en": s, "de": t})
        return out

    title = tr([patent.title], "title", "Titel")[0] if patent.title else ""

    paras = [b.text for b in patent.description if b.kind == "para"]
    heads = [b.text for b in patent.description if b.kind == "heading" and not b.fixed_de]
    paras_de = iter(tr(paras, "description", "Absatz"))
    heads_de = iter(tr(heads, "heading", "Überschrift"))
    description = []
    for b in patent.description:
        if b.kind == "para":
            description.append(("para", next(paras_de)))
        else:
            description.append(("heading", b.fixed_de or next(heads_de)))

    claims = tr(patent.claims, "claim", "Anspruch")
    abstract = tr(patent.abstract, "abstract", "Zusammenfassung")

    model = getattr(backend, "model_name", backend.name)
    render(
        GermanPatent(
            title=title,
            description=description,
            claims=claims,
            abstract=abstract,
            footer=f"Maschinelle Übersetzung ({model}) – nicht geprüft",
        ),
        pdf_out,
        source_pdf=pdf_in,
        drawing_pages=ex.drawing_pages,
    )

    if review_json:
        Path(review_json).write_text(
            json.dumps({"warnings": warnings, "segments": review}, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return Result(
        out_path=Path(pdf_out),
        warnings=warnings,
        stats={
            "pages_in": ex.n_pages,
            "drawing_pages": len(ex.drawing_pages),
            "paragraphs": len(paras),
            "claims": len(claims),
            "ocr": ex.used_ocr,
            "backend": backend.name,
            "model": model,
            "seconds": round(time.time() - t0, 1),
        },
    )
