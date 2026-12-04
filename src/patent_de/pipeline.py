"""Document (EN, PDF or DOCX) -> aligned EN/DE segments -> German patent (PDF or DOCX)."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .backends.base import Backend
from .extract import Extracted, extract
from .render import GermanPatent, render
from .sections import parse

CHUNK = 4  # segments per backend call; small so progress updates are frequent


@dataclass
class Segment:
    id: int
    section: str  # "title" | "description" | "claims" | "abstract"
    kind: str  # "title" | "heading" | "para" | "claim" | "abstract"
    en: str
    de: str = ""
    fixed: bool = False  # heading with a conventional German form; not machine translated
    warn: str = ""  # e.g. number mismatch
    page: int = 0  # 1-based page of the source this segment starts on (0 = unknown)


@dataclass
class Translation:
    segments: list[Segment] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    source_path: Path | None = None
    drawing_pages: list[int] = field(default_factory=list)
    model: str = ""
    numbered: bool = False  # source paragraphs were numbered [0001]...


@dataclass
class Result:
    out_path: Path
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


def _squash(text: str) -> str:
    """Collapse whitespace but keep line breaks (claim structure)."""
    return "\n".join(re.sub(r"[^\S\n]+", " ", ln).strip() for ln in text.split("\n")).strip()


def _case_map(texts: list[str]) -> dict[str, str]:
    """How each word is normally written in the running text (keeps acronyms such as SRS)."""
    seen: dict[str, Counter] = {}
    for t in texts:
        if t.isupper():
            continue
        for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]*", t):
            seen.setdefault(w.lower(), Counter())[w] += 1
    return {k: c.most_common(1)[0][0] for k, c in seen.items()}


def _preedit(text: str, kind: str, cases: dict[str, str] | None = None) -> str:
    """NMT models leave ALL-CAPS titles untranslated; give them sentence case."""
    if kind in ("title", "heading") and text.isupper():
        cases = cases or {}
        text = re.sub(r"[A-Za-z][A-Za-z0-9\-]*", lambda m: cases.get(m.group().lower(), m.group().lower()), text)
        return text[:1].upper() + text[1:]
    return text


_FIG = re.compile(r"\b(?:Abbildungen|Abbildung|Abb\.|Figuren|Figur|FIGS?\.?|Fig\.)\s*(?=\d)")


def _postedit(text: str, kind: str = "description") -> str:
    """Deterministic German patent conventions that models get wrong inconsistently."""
    text = _FIG.sub("Fig. ", text)
    text = re.sub(r"\bVerkörperung(en)?\b", lambda m: "Ausführungsform" + (m.group(1) or ""), text)
    if kind == "claim":
        # claims carry no leading article: "Vorrichtung nach Anspruch 1, ...", "Verfahren zum ..."
        text = re.sub(r"^(?:Ein|Eine|Einen|Der|Die|Das)\s+(?=[A-ZÄÖÜ])", "", text)
        # "... nach Anspruch 1, in dem ..." -> "..., wobei ..."
        text = re.sub(r"(Anspr(?:uch|üche|üchen)\s?[\d\s,\-–]*(?:(?:und|oder|bis)\s+\d+)?),\s+(?:in|bei)\s+(?:dem|der|denen)\b",
                      r"\1, wobei", text)
        text = re.sub(r"(?m)^(?:in|bei)\s+(?:dem|der|denen)\b", "wobei", text)
    return _squash(text)


def _check_terms(en: str, de: str) -> str:
    """'comprising' is open-ended; 'bestehend aus' would make the claim closed."""
    if re.search(r"compris", en, re.I) and not re.search(r"consist", en, re.I) and re.search(r"\bbesteh\w*\s+aus\b|\baus\b[^.;]{0,80}\bbesteh", de):
        return "check: 'comprising' may have become 'bestehend aus' (closed wording)"
    return ""


def _numbers(text: str) -> Counter:
    return Counter(re.findall(r"\d+", text))


def check_numbers(src: str, tgt: str) -> str:
    """Reference signs, claim back-references and values must survive translation."""
    s, t = _numbers(src), _numbers(tgt)
    if s == t:
        return ""
    missing = ", ".join(sorted((s - t).elements())) or "-"
    extra = ", ".join(sorted((t - s).elements())) or "-"
    return f"numbers differ (missing: {missing}; extra: {extra})"


def load(path: str | Path, force_ocr: bool = False) -> Extracted:
    path = Path(path)
    if path.suffix.lower() == ".docx":
        from .docx_io import extract_docx

        return extract_docx(path)
    return extract(path, force_ocr=force_ocr)


# backend "kind" for each segment kind
_BACKEND_KIND = {"title": "title", "heading": "heading", "para": "description", "claim": "claim", "abstract": "abstract"}
_LABEL = {"title": "Titel", "heading": "Überschrift", "para": "Absatz", "claim": "Anspruch", "abstract": "Zusammenfassung"}


def translate_document(
    path: str | Path,
    backend: Backend,
    force_ocr: bool = False,
    progress: Callable[[int, int, "Translation"], None] | None = None,
) -> Translation:
    t0 = time.time()
    ex = load(path, force_ocr=force_ocr)
    patent = parse(ex.blocks, ex.block_pages)
    if not patent.title and ex.title:  # published documents: taken from the front page
        patent.title, patent.title_page = ex.title, ex.front_page
    if not patent.abstract and ex.abstract:
        patent.abstract, patent.abstract_pages = ex.abstract, [ex.front_page] * len(ex.abstract)
    tr = Translation(
        warnings=list(patent.warnings),
        source_path=Path(path),
        drawing_pages=ex.drawing_pages,
        model=getattr(backend, "model_name", backend.name),
        numbered=patent.numbered,
    )
    tr.warnings += ex.notes
    if ex.used_ocr:
        tr.warnings.append("Source had no text layer; OCR was used. Proofread numbers and formulae.")
    if getattr(ex, "skipped_tables", 0):
        tr.warnings.append(f"{ex.skipped_tables} table(s) in the Word file were skipped.")

    segs = tr.segments

    def add(section: str, kind: str, en: str, fixed_de: str | None = None, page: int = 0) -> None:
        segs.append(Segment(len(segs), section, kind, en, de=fixed_de or "", fixed=bool(fixed_de), page=page))

    def page_of(pages: list[int], i: int) -> int:
        return pages[i] if i < len(pages) else 0

    if patent.title:
        add("title", "title", patent.title, page=patent.title_page)
    for b in patent.description:
        add("description", b.kind, b.text, b.fixed_de if b.kind == "heading" else None, page=b.page)
    for i, c in enumerate(patent.claims):
        add("claims", "claim", c, page=page_of(patent.claim_pages, i))
    for i, a in enumerate(patent.abstract):
        add("abstract", "abstract", a, page=page_of(patent.abstract_pages, i))

    cases = _case_map([s.en for s in segs])
    todo = [s for s in segs if not s.fixed]
    done = 0
    if progress:
        progress(0, len(todo), tr)  # segments are visible to the caller from here on
    # Translate in document order (so a viewer sees the text fill in top to bottom),
    # batching consecutive segments of the same kind.
    i = 0
    while i < len(todo):
        kind = todo[i].kind
        chunk = [todo[i]]
        while len(chunk) < CHUNK and i + len(chunk) < len(todo) and todo[i + len(chunk)].kind == kind:
            chunk.append(todo[i + len(chunk)])
        out = backend.translate([_preedit(s.en, kind, cases) for s in chunk], kind=_BACKEND_KIND[kind])
        flags = getattr(backend, "last_flags", {}) or {}
        for k, (s, de) in enumerate(zip(chunk, out)):
            de = _postedit(de, _BACKEND_KIND[kind])
            s.warn = "; ".join(w for w in (flags.get(k, ""), check_numbers(s.en, de), _check_terms(s.en, de)) if w)
            s.de = de
        i += len(chunk)
        done += len(chunk)
        if progress:
            progress(done, len(todo), tr)

    counters: dict[str, int] = {}
    for s in segs:
        counters[s.kind] = counters.get(s.kind, 0) + 1
        if s.warn:
            tr.warnings.append(f"{_LABEL[s.kind]} {counters[s.kind]}: {s.warn}")

    tr.stats = {
        "pages_in": ex.n_pages,
        "drawing_pages": len(ex.drawing_pages),
        "paragraphs": sum(s.kind == "para" for s in segs),
        "claims": sum(s.kind == "claim" for s in segs),
        "ocr": ex.used_ocr,
        "backend": backend.name,
        "model": tr.model,
        "seconds": round(time.time() - t0, 1),
    }
    return tr


def to_german(tr: Translation, edits: dict[int, str] | None = None) -> GermanPatent:
    """Assemble the German document; `edits` maps segment id -> corrected German text."""
    edits = edits or {}

    def de(s: Segment) -> str:
        return _squash(edits.get(s.id, s.de))

    by = lambda section: [s for s in tr.segments if s.section == section]  # noqa: E731
    title = by("title")
    return GermanPatent(
        title=de(title[0]) if title else "",
        description=[("heading" if s.kind == "heading" else "para", de(s)) for s in by("description")],
        claims=[de(s) for s in by("claims")],
        abstract=[de(s) for s in by("abstract")],
        number_paragraphs=False,
    )


def write_output(tr: Translation, out_path: str | Path, edits: dict[int, str] | None = None) -> None:
    """Write .pdf or .docx depending on the extension of out_path."""
    out_path = Path(out_path)
    german = to_german(tr, edits)
    if out_path.suffix.lower() == ".docx":
        from .docx_io import render_docx

        render_docx(german, out_path)
        return
    src = tr.source_path if tr.source_path and tr.source_path.suffix.lower() == ".pdf" else None
    render(german, out_path, source_pdf=src, drawing_pages=tr.drawing_pages if src else None)


def translate_file(
    path_in: str | Path,
    path_out: str | Path,
    backend: Backend,
    force_ocr: bool = False,
    review_json: str | Path | None = None,
) -> Result:
    tr = translate_document(path_in, backend, force_ocr=force_ocr)
    write_output(tr, path_out)
    if review_json:
        Path(review_json).write_text(
            json.dumps({"warnings": tr.warnings, "segments": [asdict(s) for s in tr.segments]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return Result(out_path=Path(path_out), warnings=tr.warnings, stats=tr.stats)


translate_pdf = translate_file  # backwards-compatible name
