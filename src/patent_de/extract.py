"""PDF -> text blocks. Uses the PDF text layer; falls back to local Tesseract OCR for scans."""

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


@dataclass
class Extracted:
    blocks: list[str] = field(default_factory=list)  # raw text blocks, newlines preserved
    drawing_pages: list[int] = field(default_factory=list)  # 0-based page indices
    used_ocr: bool = False
    n_pages: int = 0
    skipped_tables: int = 0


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


def _page_blocks(page: fitz.Page) -> list[str]:
    out = []
    for b in page.get_text("blocks", sort=True):
        if b[6] != 0:  # image block
            continue
        text = b[4].strip()
        if text:
            out.append(text)
    return out


def extract(pdf_path: str | Path, force_ocr: bool = False) -> Extracted:
    doc = fitz.open(pdf_path)
    result = Extracted(n_pages=doc.page_count)

    total_chars = sum(len(p.get_text("text").strip()) for p in doc)
    result.used_ocr = force_ocr or (total_chars / max(doc.page_count, 1) < SCAN_AVG_CHARS_PER_PAGE)

    for i, page in enumerate(doc):
        if result.used_ocr:
            blocks = [b.strip() for b in re.split(r"\n\s*\n", _ocr_page(page)) if b.strip()]
        else:
            blocks = _page_blocks(page)
        blocks = [b for b in blocks if not _PAGE_NUM.match(b)]

        n_words = sum(len(b.split()) for b in blocks)
        has_graphics = bool(page.get_drawings()) or bool(page.get_images())
        if n_words < DRAWING_PAGE_MAX_WORDS and (has_graphics or result.used_ocr):
            result.drawing_pages.append(i)
            continue
        result.blocks.extend(blocks)

    doc.close()
    return result


def join_lines(raw: str) -> str:
    """Merge the hard line breaks of a PDF block into one paragraph, undoing hyphenation."""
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
