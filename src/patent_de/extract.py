"""PDF -> paragraphs. Uses the PDF text layer; falls back to local Tesseract OCR for scans.

PDFs store positioned line fragments, not paragraphs, and published patents add
bibliographic front pages, running headers, margin line numbers, two text columns,
drawing sheets and search reports. This module removes the furniture, puts the
fragments in reading order and rebuilds paragraphs from line geometry: a line
continues the previous one only if the previous line was "full" (the next word
would not have fitted on it).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

# A page with fewer words than this (and graphics on it) is a drawing sheet, carried over as-is.
DRAWING_PAGE_MAX_WORDS = 40
# Below this average, the PDF is assumed to be a scan and OCR is used.
SCAN_AVG_CHARS_PER_PAGE = 100

_PAGE_NUM = re.compile(r"^\s*(?:-\s*)?\d{1,4}(?:\s*-)?\s*$|^\s*(?:page|seite)\s+\d+(\s+(of|von)\s+\d+)?\s*$", re.I)
# A line that starts a new numbered item: "[0012] ...", "3. A device ...", "3) ..."
_STARTS_ITEM = re.compile(r"^\s*(?:\[\s*\d{3,5}\s*\]|\d{1,3}\s?[.)]\s+\S)")
_INID = re.compile(r"^\(\s*(\d{2})\s*\)")  # bibliographic field codes on a front page: (12), (54), (57)
_SHEET = re.compile(r"\bSheet\s+\d+\s+of\s+\d+\b", re.I)
_TRAILER = re.compile(r"SEARCH\s+REPORT|REFERENCES\s+CITED\s+IN\s+THE\s+DESCRIPTION", re.I)
_LINE_NO = re.compile(r"^\d{1,3}$")


@dataclass
class Extracted:
    blocks: list[str] = field(default_factory=list)  # one string per paragraph, no line breaks
    block_pages: list[int] = field(default_factory=list)  # 1-based source page of each block (PDF only)
    front_page: int = 0  # 1-based page the title/abstract were taken from, 0 if none
    drawing_pages: list[int] = field(default_factory=list)  # 0-based page indices
    used_ocr: bool = False
    n_pages: int = 0
    skipped_tables: int = 0
    title: str = ""  # from a bibliographic front page, field (54)
    abstract: list[str] = field(default_factory=list)  # from a front page, field (57)
    notes: list[str] = field(default_factory=list)  # what was left out, for the user


@dataclass
class _Line:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    first_w: float  # width of the first word
    col: int = 0  # 0 = single column / full width, 1 = left, 2 = right
    right: float = 0.0  # right text margin of this line's column
    words: list = field(default_factory=list)  # (x0, y0, x1, y1, text)

    @property
    def h(self) -> float:
        return self.y1 - self.y0


# ---------------------------------------------------------------- reading a page

def _ocr_textpage(page: fitz.Page):
    """Tesseract via PyMuPDF: gives words with positions, so scans get the same treatment."""
    try:
        return page.get_textpage_ocr(language="eng", dpi=300, full=True)
    except Exception:  # noqa: BLE001  tessdata not found, etc.
        return None


def _ocr_plain(page: fitz.Page, lang: str = "eng") -> str:
    if not shutil.which("tesseract"):
        raise RuntimeError("PDF has no text layer and tesseract is not installed (needed for OCR).")
    png = page.get_pixmap(dpi=300).tobytes("png")
    res = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", "3"],
                         input=png, capture_output=True, check=True)
    return res.stdout.decode("utf-8", errors="replace")


def _mk(page_no: int, words: list) -> _Line:
    """A line fragment from its words, each (x0, y0, x1, y1, text), in reading order."""
    return _Line(page_no, min(w[0] for w in words), min(w[1] for w in words), max(w[2] for w in words),
                 max(w[3] for w in words), " ".join(w[4] for w in words), words[0][2] - words[0][0],
                 words=list(words))


def _pieces(page: fitz.Page, page_no: int, textpage=None) -> list[_Line]:
    """Raw line fragments as stored in the PDF (one visual line may be several fragments)."""
    groups: dict[tuple[int, int], list] = {}
    for w in page.get_text("words", textpage=textpage):  # x0, y0, x1, y1, word, block, line, word_no
        groups.setdefault((w[5], w[6]), []).append(w)
    out = []
    for ws in groups.values():
        ws.sort(key=lambda w: w[7])
        out.append(_mk(page_no, [w[:5] for w in ws]))
    return out


def _pct(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def _is_margin_number(text: str) -> bool:
    t = text.strip()
    return bool(_LINE_NO.match(t)) and int(t) % 5 == 0 and int(t) > 0


def _gutter(pieces: list[_Line], width: float) -> float | None:
    """x position of the empty band between two text columns, or None for a single column.

    Works on words, because some text layers store a left-column line and the
    right-column line beside it as one fragment.
    """
    words = [w for p in pieces for w in p.words if not _is_margin_number(w[4])]
    if len(words) < 80:
        return None
    xs, cover = [], []
    x = 0.38 * width
    while x <= 0.62 * width:
        xs.append(x)
        cover.append(sum(1 for w in words if w[0] < x < w[2]))
        x += 2
    limit = 0.01 * len(words) + 1
    # longest run of x positions that (almost) no word crosses
    best: tuple[int, int] | None = None
    start = None
    for i, c in enumerate(cover + [limit + 1]):
        if c <= limit and start is None:
            start = i
        elif c > limit and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    if best is None or best[1] - best[0] < 3:  # band narrower than ~6pt: not a gutter
        return None
    g = (xs[best[0]] + xs[best[1] - 1]) / 2
    left = sum(1 for w in words if w[2] <= g)
    if min(left, len(words) - left) < max(15, 0.05 * len(words)):
        return None
    return g


def _split_at_gutter(pieces: list[_Line], g: float) -> list[_Line]:
    """Cut fragments that run across both columns, dropping line numbers printed in the gutter."""
    out = []
    for p in pieces:
        left = [w for w in p.words if (w[0] + w[2]) / 2 < g]
        right = [w for w in p.words if (w[0] + w[2]) / 2 >= g]
        while left and _is_margin_number(left[-1][4]) and left[-1][2] > g - 18:
            left.pop()
        while right and _is_margin_number(right[0][4]) and right[0][0] < g + 18:
            right.pop(0)
        if left and right:
            gaps = sorted(b[0] - a[2] for a, b in zip(p.words, p.words[1:]) if b[0] > a[2])
            word_gap = gaps[len(gaps) // 2] if gaps else 3.0
            if right[0][0] - left[-1][2] <= min(0.8 * p.h, 2.5 * word_gap + 1):
                out.append(p)  # a real full-width line: the words run straight through
                continue
        out += [_mk(p.page, ws) for ws in (left, right) if ws]
    return out


def _rows(pieces: list[_Line], col: int) -> list[_Line]:
    """Merge fragments on one baseline (a "1." label and its text) into visual lines, top to bottom."""
    pieces = sorted(pieces, key=lambda l: (l.y0, l.x0))
    rows: list[list[_Line]] = []
    for ln in pieces:
        if rows:
            ref = rows[-1][0]
            # same baseline: compare vertical centres (OCR boxes are tall and overlap the next line)
            if abs((ref.y0 + ref.y1) - (ln.y0 + ln.y1)) / 2 < 0.3 * min(ref.h, ln.h):
                rows[-1].append(ln)
                continue
        rows.append([ln])
    out = []
    for row in rows:
        row.sort(key=lambda l: l.x0)
        merged = _mk(row[0].page, [w for l in row for w in l.words])
        merged.col = col
        out.append(merged)
    return out


def _drop_line_numbers(pieces: list[_Line], gutter: float | None) -> list[_Line]:
    """Remove 5, 10, 15 ... printed in the margin or between the columns."""
    long = [p for p in pieces if len(p.text) > 30]
    if len(long) < 5:
        return pieces
    body_left, body_right = _pct([p.x0 for p in long], 0.1), _pct([p.x1 for p in long], 0.9)

    def is_line_no(p: _Line) -> bool:
        if not _is_margin_number(p.text):
            return False
        if gutter is not None and abs((p.x0 + p.x1) / 2 - gutter) < 18:
            return True
        return p.x1 < body_left - 2 or p.x0 > body_right + 2

    return [p for p in pieces if not is_line_no(p)]


def _fits_gutter(pieces: list[_Line], g: float) -> bool:
    """True if (almost) no word on the page crosses x = g and there is text on both sides."""
    words = [w for p in pieces for w in p.words if not _is_margin_number(w[4])]
    crossing = sum(1 for w in words if w[0] < g - 2 and w[2] > g + 2)
    return crossing <= 0.01 * len(words) + 1 and any(w[0] > g for w in words) and any(w[2] < g for w in words)


def _ordered_lines(pieces: list[_Line], width: float, doc_gutter: float | None = None) -> list[_Line]:
    """Visual lines of a page in reading order, handling one or two columns.

    doc_gutter: the column gap used by the rest of the document, for pages with too
    little text to detect it on their own (typically the last page).
    """
    gutter = _gutter(pieces, width)
    if gutter is None and doc_gutter is not None and _fits_gutter(pieces, doc_gutter):
        gutter = doc_gutter
    if gutter is not None:
        pieces = _split_at_gutter(pieces, gutter)
    pieces = _drop_line_numbers(pieces, gutter)
    if gutter is None:
        lines = _rows(pieces, 0)
    else:
        text_w = _pct([p.x1 for p in pieces], 0.95) - _pct([p.x0 for p in pieces], 0.05)
        spanning = [p for p in pieces if p.x0 < gutter - 12 and p.x1 > gutter + 12 and p.x1 - p.x0 > 0.6 * text_w]
        # short fragments that straddle the gutter belong to the column holding most of them
        cols = [p for p in pieces if p not in spanning]
        lines = []
        # Full-width lines split the page into bands; inside a band read left column, then right.
        cuts = sorted(_rows(spanning, 0), key=lambda l: l.y0)
        edges = [float("-inf")] + [c.y0 for c in cuts] + [float("inf")]
        for i in range(len(edges) - 1):
            if i > 0:
                lines.append(cuts[i - 1])
            band = [p for p in cols if edges[i] <= p.y0 < edges[i + 1]]
            lines += _rows([p for p in band if (p.x0 + p.x1) / 2 < gutter], 1)
            lines += _rows([p for p in band if (p.x0 + p.x1) / 2 >= gutter], 2)
    for col in {l.col for l in lines}:
        group = [l for l in lines if l.col == col]
        right = _pct([l.x1 for l in group], 0.95)
        for l in group:
            l.right = right
    return lines


# ---------------------------------------------------------------- document furniture

def _header_key(text: str) -> str:
    return re.sub(r"[^\w#]+|_", "", re.sub(r"\d+", "#", text)).lower()  # ignores OCR punctuation noise


def _furniture_keys(pages: list[dict]) -> set[str]:
    """Texts that repeat in the top/bottom margin of many pages (running headers, footers)."""
    seen: Counter = Counter()
    for pg in pages:
        keys = {_header_key(p.text) for p in pg["pieces"] if _in_margin(p, pg["height"])}
        seen.update(k for k in keys if 3 <= len(k) <= 60)  # headers are short; body lines are not
    need = max(3, 0.25 * len(pages))
    return {k for k, n in seen.items() if n >= need}


def _in_margin(p: _Line, height: float) -> bool:
    return p.y1 < 0.12 * height or p.y0 > 0.92 * height


def _front_page(pieces: list[_Line], width: float) -> tuple[str, list[str]]:
    """Title (54) and abstract (57) from a bibliographic front page."""
    title, abstract = "", []
    pieces = _split_at_gutter(pieces, _gutter(pieces, width) or width / 2)
    halves = {side: _rows([p for p in pieces if ((p.x0 + p.x1) / 2 < width / 2) == (side == "l")], 0)
              for side in ("l", "r")}
    for rows in halves.values():
        for i, row in enumerate(rows):
            m = _INID.match(row.text)
            if not m:
                continue
            code, rest = m.group(1), row.text[m.end():].strip()
            if code == "54" and not title:
                parts = [rest] if rest else []
                last = row
                for nxt in rows[i + 1:]:  # continuation lines: directly below, upper-case
                    if _INID.match(nxt.text) or nxt.y0 - last.y1 > 1.2 * row.h or nxt.text != nxt.text.upper():
                        break
                    parts.append(nxt.text)
                    last = nxt
                title = join_lines("\n".join(parts))
            elif code == "57" and not abstract:
                in_right_col = row.x0 > 0.45 * width
                body = [p for p in pieces if p.y0 > row.y0 + 0.5 * row.h and not _INID.match(p.text)
                        and (not in_right_col or p.x0 > 0.45 * width)]
                body.sort(key=lambda l: (l.y0, l.x0))
                stop = next((k for k, q in enumerate(body)
                             if re.search(r"\d+\s+Claims?\s*,\s*\d+\s+Drawing", q.text, re.I)), len(body))
                body = [q for q in body[:stop] if not re.fullmatch(r"\W*abstract\W*", q.text, re.I)]
                lines = _rows(body, 0) if in_right_col else _ordered_lines(body, width)
                for l in lines:
                    l.right = l.right or _pct([x.x1 for x in lines], 0.95)
                paras = _paragraphs(lines)
                if rest and not re.fullmatch(r"\W*abstract\W*", rest, re.I):
                    paras = [join_lines(rest + "\n" + paras[0])] + paras[1:] if paras else [rest]
                # An abstract is a single paragraph; next to a figure its lines are ragged.
                paras = [t for t in paras if sum(c.isalpha() for c in t) > 0.6 * len(t.replace(" ", ""))]
                one = re.sub(r"^\W*abstract\W*", "", join_lines("\n".join(paras)), flags=re.I)
                abstract = [one] if len(one) > 40 else []
    return title, abstract


# ---------------------------------------------------------------- paragraphs

def _paragraphs(lines: list[_Line], pages_out: list[int] | None = None) -> list[str]:
    """Paragraph texts; if pages_out is given, the 1-based page each one starts on is appended to it."""
    if not lines:
        return []
    # Line pitch inside a paragraph: the lower quartile of all line-to-line distances
    # (the median is pulled up by paragraph gaps on pages with many short paragraphs).
    dists = sorted(b.y0 - a.y0 for a, b in zip(lines, lines[1:])
                   if a.page == b.page and a.col == b.col and b.y0 - a.y0 > 1)
    pitch = dists[len(dists) // 4] if dists else 0.0

    def caps(l: _Line) -> bool:
        letters = [c for c in l.text if c.isalpha()]
        return len(letters) >= 4 and all(c.isupper() for c in letters)

    # Line heights are noisy in OCR text layers; only trust them as a font-size signal when stable.
    rel = sorted(abs(b.h - a.h) / a.h for a, b in zip(lines, lines[1:]) if a.h > 0)
    stable_heights = bool(rel) and rel[len(rel) // 2] < 0.03
    vocab = _vocabulary(lines)

    paras: list[list[_Line]] = [[lines[0]]]
    for cur in lines[1:]:
        prev = paras[-1][-1]
        same_col = prev.page == cur.page and prev.col == cur.col
        # A title or heading set on two centred lines: both upper-case, same size, normal pitch.
        if (same_col and caps(prev) and caps(cur) and (not stable_heights or abs(cur.h - prev.h) <= 0.2 * prev.h)
                and pitch and cur.y0 - prev.y0 <= 1.5 * pitch + 2 and len(paras[-1]) < 3
                and not _is_known_heading(cur.text) and not _is_known_heading(prev.text)):
            paras[-1].append(cur)
            continue
        # Would the first word of `cur` have fitted at the end of `prev`? Then prev ended a paragraph.
        prev_full = (prev.right - prev.x1) < cur.first_w + 0.3 * prev.h
        # Across a page or column break geometry says little; a sentence that is plainly
        # unfinished ("... with the" / "contact.") continues.
        if not same_col and prev.text[-1:] not in ".:;!?" and cur.text[:1].islower() and not _STARTS_ITEM.match(cur.text):
            paras[-1].append(cur)
            continue
        new = (
            not prev_full
            or bool(_STARTS_ITEM.match(cur.text))
            or (same_col and pitch and cur.y0 - prev.y0 > 1.5 * pitch + 2)  # extra vertical gap
            or (stable_heights and abs(cur.h - prev.h) > 0.2 * prev.h)  # font size: heading vs body
            or (same_col and cur.x0 - prev.x0 > 6 and len(paras[-1]) > 1)  # first-line indent
        )
        if new:
            paras.append([cur])
        else:
            paras[-1].append(cur)
    out = []
    for para in paras:
        text = _join_para(para, vocab)
        if text:
            out.append(text)
            if pages_out is not None:
                pages_out.append(para[0].page + 1)
    return out


def _vocabulary(lines: list[_Line]) -> set[str]:
    """Words seen inside lines (not at a line edge, where they may be half of a broken word)."""
    vocab: set[str] = set()
    for l in lines:
        vocab.update(t.lower() for t in l.text.split()[1:-1] if t.isalpha())
    return vocab


def _join_para(lines: list[_Line], vocab: set[str]) -> str:
    """Join the lines of a paragraph. Besides "exe-/cuted", repair words broken across lines
    with the hyphen lost ("con/tinuation"), which OCR text layers do: join the two halves when
    the result is a word used elsewhere in the document and a half on its own is not."""
    out = ""
    for l in lines:
        text = l.text.strip()
        if not text:
            continue
        if out:
            a, b = out.rsplit(" ", 1)[-1], text.split(" ", 1)[0]
            bw = b.rstrip(".,;:)")
            if (a.isalpha() and bw.isalpha() and bw.islower() and (a + bw).lower() in vocab
                    and (a.lower() not in vocab or bw.lower() not in vocab)):
                out += text
                continue
        out = join_lines(out + "\n" + text) if out else text
    return re.sub(r"\s+", " ", out).strip()


def _is_known_heading(text: str) -> bool:
    from .sections import HEADINGS_DE, _norm_heading  # local import: sections imports this module

    return _norm_heading(re.sub(r"\s*-\s*", "-", text)) in HEADINGS_DE


def _tidy_ocr_spacing(blocks: list[str]) -> list[str]:
    """Some text layers put a space before every punctuation mark ("U . S . Patent ( 12 )")."""
    text = " ".join(blocks)
    if len(re.findall(r"\w [.,;:)]", text)) < 3 * max(len(text) // 1000, 1):
        return blocks
    out = []
    for b in blocks:
        b = re.sub(r"\s+([,.;:)\]])", r"\1", b)
        b = re.sub(r"([(\[])\s+", r"\1", b)
        b = re.sub(r"(\d),\s(\d{3})\b", r"\1,\2", b)  # 9, 876, 543 -> 9,876,543
        b = re.sub(r"(\w) - (\w)", r"\1-\2", b)  # three - point -> three-point
        b = re.sub(r"(\d) / (\d)", r"\1/\2", b)
        b = re.sub(r"“ | ”", lambda m: m.group().strip(), b)
        out.append(b)
    return out


def extract(pdf_path: str | Path, force_ocr: bool = False) -> Extracted:
    doc = fitz.open(pdf_path)
    result = Extracted(n_pages=doc.page_count)

    total_chars = sum(len(p.get_text("text").strip()) for p in doc)
    result.used_ocr = force_ocr or (total_chars / max(doc.page_count, 1) < SCAN_AVG_CHARS_PER_PAGE)

    pages: list[dict] = []
    plain_ocr: dict[int, list[str]] = {}
    for i, page in enumerate(doc):
        tp = _ocr_textpage(page) if result.used_ocr else None
        if result.used_ocr and tp is None:  # no positions available: plain OCR text for this page
            plain_ocr[i] = [join_lines(b) for b in re.split(r"\n\s*\n", _ocr_plain(page)) if b.strip()]
            pieces = []
        else:
            pieces = _pieces(page, i, tp)
        pages.append({
            "no": i, "pieces": pieces, "width": page.rect.width, "height": page.rect.height,
            "graphics": bool(page.get_drawings()) or bool(page.get_images()) or result.used_ocr,
            "words": sum(len(p.text.split()) for p in pieces) + sum(len(b.split()) for b in plain_ocr.get(i, [])),
        })

    typical_words = _pct([pg["words"] for pg in pages], 0.9) if pages else 0
    gutters = [g for pg in pages if (g := _gutter(pg["pieces"], pg["width"])) is not None]
    doc_gutter = _pct(gutters, 0.5) if len(gutters) >= 2 else None
    furniture = _furniture_keys(pages)
    lines: list[_Line] = []
    skipped_front = skipped_tail = 0
    tail_from = None
    for pg in pages:
        i, pieces = pg["no"], pg["pieces"]
        text = " ".join(p.text for p in pieces)
        top = " ".join(p.text for p in pieces if p.y0 < 0.25 * pg["height"])

        if tail_from is not None or (i > 0 and _TRAILER.search(top)):
            tail_from = i if tail_from is None else tail_from  # search report etc.: skip to the end
            skipped_tail += 1
            continue
        if sum(bool(_INID.match(p.text)) for p in pieces) >= 4:  # bibliographic front page
            title, abstract = _front_page(pieces, pg["width"])
            if (title and not result.title) or (abstract and not result.abstract):
                result.front_page = result.front_page or i + 1
            result.title = result.title or title
            result.abstract = result.abstract or abstract
            skipped_front += 1
            continue
        # continuation of the front matter (long "References Cited" lists)
        if i <= 3 and not lines and re.search(r"cited\s+by\s+examiner|References\s+Cited", text, re.I):
            skipped_front += 1
            continue
        is_drawing = pg["graphics"] and (
            pg["words"] < DRAWING_PAGE_MAX_WORDS
            or bool(_SHEET.search(top))
            or (pg["words"] < 0.3 * typical_words and bool(re.search(r"\bFIG", text)))
        )
        if is_drawing:
            result.drawing_pages.append(i)
            continue
        if i in plain_ocr:
            kept = [b for b in plain_ocr[i] if b and not _PAGE_NUM.match(b)]
            result.blocks.extend(kept)
            result.block_pages.extend([i + 1] * len(kept))
            continue

        body = [p for p in pieces
                if not (_in_margin(p, pg["height"]) and (_header_key(p.text) in furniture or _PAGE_NUM.match(p.text)))]
        page_lines = _ordered_lines(body, pg["width"], doc_gutter)
        # a bare number as the first or last thing on a page is a page number
        by_y = sorted(page_lines, key=lambda l: l.y0)
        for edge in (by_y[:1] + by_y[-1:]):
            if _PAGE_NUM.match(edge.text) and len(page_lines) > 3:
                page_lines.remove(edge)
        lines.extend(page_lines)

    para_pages: list[int] = []
    result.blocks = _tidy_ocr_spacing(_paragraphs(lines, para_pages)) + result.blocks
    result.block_pages = para_pages + result.block_pages
    result.title = _tidy_ocr_spacing([result.title])[0] if result.title else ""
    result.abstract = _tidy_ocr_spacing(result.abstract)
    if skipped_front:
        result.notes.append(f"{skipped_front} bibliographic front page(s) were left out.")
    if skipped_tail:
        result.notes.append(f"{skipped_tail} page(s) at the end (search report / citations) were left out.")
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
