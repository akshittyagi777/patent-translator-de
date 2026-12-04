"""PDF -> paragraphs. Uses the PDF text layer; falls back to local Tesseract OCR for scans.

PDFs store positioned lines, not paragraphs. Paragraphs are rebuilt from line
geometry: a line continues the previous one only if the previous line was "full"
(the next word would not have fitted on it). Assumes a single text column.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

# A page with fewer words than this is treated as a drawing sheet and carried over as-is.
DRAWING_PAGE_MAX_WORDS = 40
# Below this average, the PDF is assumed to be a scan and OCR is used.
SCAN_AVG_CHARS_PER_PAGE = 100

_PAGE_NUM = re.compile(r"^\s*(?:-\s*)?\d{1,4}(?:\s*-)?\s*$|^\s*(?:page|seite)\s+\d+(\s+(of|von)\s+\d+)?\s*$", re.I)
# A line that starts a new numbered item: "[0012] ...", "3. A device ...", "3) ..."
_STARTS_ITEM = re.compile(r"^\s*(?:\[\s*\d{3,5}\s*\]|\d{1,3}[.)]\s+\S)")


@dataclass
class Extracted:
    blocks: list[str] = field(default_factory=list)  # one string per paragraph, no line breaks
    drawing_pages: list[int] = field(default_factory=list)  # 0-based page indices
    used_ocr: bool = False
    n_pages: int = 0
    skipped_tables: int = 0


@dataclass
class _Line:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    first_w: float  # width of the first word

    @property
    def h(self) -> float:
        return self.y1 - self.y0


def _ocr_page(page: fitz.Page, lang: str = "eng") -> str:
    if not shutil.which("tesseract"):
        raise RuntimeError("PDF has no text layer and tesseract is not installed (needed for OCR).")
    png = page.get_pixmap(dpi=300).tobytes("png")
    res = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", lang, "--psm", "3"],
        input=png,
        capture_output=True,
        check=True,
    )
    return res.stdout.decode("utf-8", errors="replace")


def _page_lines(page: fitz.Page, page_no: int) -> list[_Line]:
    """Visual text lines of a page, top to bottom."""
    groups: dict[tuple[int, int], list] = {}
    for w in page.get_text("words"):  # x0, y0, x1, y1, word, block, line, word_no
        groups.setdefault((w[5], w[6]), []).append(w)
    lines = []
    for ws in groups.values():
        ws.sort(key=lambda w: w[7])
        lines.append(_Line(page_no, min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws),
                           max(w[3] for w in ws), " ".join(w[4] for w in ws), ws[0][2] - ws[0][0]))
    lines.sort(key=lambda l: (l.y0, l.x0))

    # Pieces on the same baseline (e.g. a "1." label and its text, split by a tab) form one line.
    rows: list[list[_Line]] = []
    for ln in lines:
        if rows:
            ref = rows[-1][0]
            overlap = min(ref.y1, ln.y1) - max(ref.y0, ln.y0)
            if overlap > 0.5 * min(ref.h, ln.h):
                rows[-1].append(ln)
                continue
        rows.append([ln])
    out = []
    for row in rows:
        row.sort(key=lambda l: l.x0)
        out.append(_Line(page_no, row[0].x0, min(l.y0 for l in row), row[-1].x1, max(l.y1 for l in row),
                         " ".join(l.text for l in row), row[0].first_w))
    return out


def _paragraphs(lines: list[_Line]) -> list[str]:
    if not lines:
        return []
    xs = sorted(l.x1 for l in lines)
    right = xs[min(len(xs) - 1, int(0.95 * len(xs)))]  # right text margin of the document

    # Line pitch inside a paragraph: the lower quartile of all line-to-line distances
    # (the median is pulled up by paragraph gaps on pages with many short paragraphs).
    dists = sorted(
        b.y0 - a.y0 for a, b in zip(lines, lines[1:]) if a.page == b.page and b.y0 - a.y0 > 1
    )
    pitch = dists[len(dists) // 4] if dists else 0.0

    paras: list[list[_Line]] = [[lines[0]]]
    for cur in lines[1:]:
        prev = paras[-1][-1]
        same_page = prev.page == cur.page
        # Would the first word of `cur` have fitted at the end of `prev`? Then prev ended a paragraph.
        prev_full = (right - prev.x1) < cur.first_w + 0.3 * prev.h
        new = (
            not prev_full
            or bool(_STARTS_ITEM.match(cur.text))
            or (same_page and pitch and cur.y0 - prev.y0 > 1.5 * pitch + 2)  # extra vertical gap
            or abs(cur.h - prev.h) > 0.2 * prev.h  # different font size (heading vs body)
            or (same_page and cur.x0 - prev.x0 > 6 and len(paras[-1]) > 1)  # first-line indent
        )
        if new:
            paras.append([cur])
        else:
            paras[-1].append(cur)
    return [t for t in (join_lines("\n".join(l.text for l in p)) for p in paras) if t]


def extract(pdf_path: str | Path, force_ocr: bool = False) -> Extracted:
    doc = fitz.open(pdf_path)
    result = Extracted(n_pages=doc.page_count)

    total_chars = sum(len(p.get_text("text").strip()) for p in doc)
    result.used_ocr = force_ocr or (total_chars / max(doc.page_count, 1) < SCAN_AVG_CHARS_PER_PAGE)

    lines: list[_Line] = []
    for i, page in enumerate(doc):
        has_graphics = bool(page.get_drawings()) or bool(page.get_images())
        if result.used_ocr:
            blocks = [join_lines(b) for b in re.split(r"\n\s*\n", _ocr_page(page)) if b.strip()]
            blocks = [b for b in blocks if b and not _PAGE_NUM.match(b)]
            if sum(len(b.split()) for b in blocks) < DRAWING_PAGE_MAX_WORDS:
                result.drawing_pages.append(i)
            else:
                result.blocks.extend(blocks)
            continue
        page_lines = [l for l in _page_lines(page, i) if not _PAGE_NUM.match(l.text)]
        if sum(len(l.text.split()) for l in page_lines) < DRAWING_PAGE_MAX_WORDS and has_graphics:
            result.drawing_pages.append(i)
            continue
        lines.extend(page_lines)

    if not result.used_ocr:
        result.blocks = _paragraphs(lines)
    doc.close()
    return result


def join_lines(raw: str) -> str:
    """Merge the hard line breaks of a block into one paragraph, undoing hyphenation."""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    out = ""
    for ln in lines:
        if out.endswith("-") and ln[:1].islower():
            out = out[:-1] + ln
        elif out:
            out += " " + ln
        else:
            out = ln
    return re.sub(r"\s+", " ", out).strip()
