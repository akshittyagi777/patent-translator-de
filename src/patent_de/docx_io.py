"""Word (.docx) input and output."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

from .extract import Extracted
from .render import GermanPatent

FONT = "Times New Roman"


def extract_docx(path: str | Path) -> Extracted:
    """One text block per Word paragraph. Tables, images and text boxes are skipped."""
    doc = Document(str(path))
    blocks = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ex = Extracted(blocks=blocks, n_pages=0)
    ex.skipped_tables = len(doc.tables)
    return ex


def _run(par, text: str, bold: bool = False, size: float = 11):
    r = par.add_run(text)
    r.bold = bold
    r.font.size = Pt(size)
    r.font.name = FONT
    r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    return r


def _par(doc, text: str, *, bold=False, size=11, align=WD_ALIGN_PARAGRAPH.JUSTIFY, before=0, after=8, hanging=False):
    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.alignment = align
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    fmt.line_spacing = 1.5
    if hanging:
        fmt.left_indent, fmt.first_line_indent = Mm(9), Mm(-9)
    for i, part in enumerate(text.split("\n")):  # keep line structure inside a claim
        if i:
            p.add_run().add_break()
        _run(p, part, bold=bold, size=size)
    return p


def render_docx(patent: GermanPatent, out_path: str | Path) -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin = Mm(25), Mm(20)
    sec.top_margin, sec.bottom_margin = Mm(25), Mm(22)
    center = WD_ALIGN_PARAGRAPH.CENTER
    left = WD_ALIGN_PARAGRAPH.LEFT

    def page_break():
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    started = False
    if patent.description:
        _par(doc, "Beschreibung", bold=True, size=13, align=center, after=14)
        started = True
    if patent.title:
        _par(doc, patent.title, bold=True, size=14, align=center, after=18)
        started = True
    n = 0
    for kind, text in patent.description:
        if kind == "heading":
            _par(doc, text, bold=True, align=left, before=10, after=6)
        elif patent.number_paragraphs:
            n += 1
            _par(doc, f"[{n:04d}]  {text}")
        else:
            _par(doc, text)

    if patent.claims:
        if started:
            page_break()
        started = True
        _par(doc, "Patentansprüche", bold=True, size=13, align=center, after=14)
        for i, text in enumerate(patent.claims, 1):
            _par(doc, f"{i}.\t{text}", hanging=True)

    if patent.abstract:
        if started:
            page_break()
        _par(doc, "Zusammenfassung", bold=True, size=13, align=center, after=14)
        if patent.title:
            _par(doc, patent.title, bold=True, size=14, align=center, after=18)
        for text in patent.abstract:
            _par(doc, text)

    if patent.footer:
        fp = sec.footer.paragraphs[0]
        fp.alignment = left
        r = _run(fp, patent.footer, size=7)
        r.font.color.rgb = None

    doc.core_properties.title = patent.title
    doc.core_properties.author = ""
    doc.save(str(out_path))
