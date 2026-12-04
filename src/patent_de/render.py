"""Render a translated patent as a German-style patent document (A4 PDF)."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

import pymupdf as fitz
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

# Unicode fonts (regular, bold) tried in order; Helvetica (Latin-1 only) is the fallback.
_FONT_CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    ("/usr/share/fonts/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/dejavu/DejaVuSerif-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf"),
    ("C:/Windows/Fonts/times.ttf", "C:/Windows/Fonts/timesbd.ttf"),
]


@dataclass
class GermanPatent:
    title: str
    description: list[tuple[str, str]]  # (kind, text) with kind in {"heading", "para"}
    claims: list[str]
    abstract: list[str]
    footer: str = ""
    number_paragraphs: bool = False  # [0001] numbering (off: outputs carry no paragraph numbers)
    warnings: list[str] = field(default_factory=list)


def _fonts() -> tuple[str, str]:
    for regular, bold in _FONT_CANDIDATES:
        if Path(regular).exists() and Path(bold).exists():
            try:
                pdfmetrics.registerFont(TTFont("Body", regular))
                pdfmetrics.registerFont(TTFont("Body-Bold", bold))
                return "Body", "Body-Bold"
            except Exception:
                continue
    return "Times-Roman", "Times-Bold"


def render(patent: GermanPatent, out_path: str | Path, source_pdf: str | Path | None = None,
           drawing_pages: list[int] | None = None) -> None:
    regular, bold = _fonts()
    body = ParagraphStyle("body", fontName=regular, fontSize=11, leading=16.5, alignment=TA_JUSTIFY, spaceAfter=8)
    title = ParagraphStyle("title", fontName=bold, fontSize=14, leading=19, alignment=TA_CENTER, spaceAfter=18)
    h1 = ParagraphStyle("h1", fontName=bold, fontSize=13, leading=18, alignment=TA_CENTER, spaceBefore=6, spaceAfter=14)
    h2 = ParagraphStyle("h2", fontName=bold, fontSize=11, leading=16, spaceBefore=10, spaceAfter=6)
    claim = ParagraphStyle("claim", parent=body, leftIndent=9 * mm, firstLineIndent=-9 * mm)

    def body_text(text: str) -> str:
        return escape(text).replace("\n", "<br/>")

    story = []
    if patent.description:
        story.append(Paragraph("Beschreibung", h1))
    if patent.title:
        story.append(Paragraph(escape(patent.title), title))
    n = 0
    for kind, text in patent.description:
        if kind == "heading":
            story.append(Paragraph(escape(text), h2))
        elif patent.number_paragraphs:
            n += 1
            story.append(Paragraph(f"[{n:04d}]&nbsp;&nbsp;{body_text(text)}", body))
        else:
            story.append(Paragraph(body_text(text), body))

    if patent.claims:
        if story:
            story.append(PageBreak())
        story.append(Paragraph("Patentansprüche", h1))
        for i, text in enumerate(patent.claims, 1):
            story.append(Paragraph(f"{i}.&nbsp;&nbsp;{body_text(text)}", claim))

    if patent.abstract:
        if story:
            story.append(PageBreak())
        story.append(Paragraph("Zusammenfassung", h1))
        if patent.title:
            story.append(Paragraph(escape(patent.title), title))
        story += [Paragraph(body_text(t), body) for t in patent.abstract]

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 9)
        canvas.drawCentredString(A4[0] / 2, 12 * mm, str(doc.page))
        if patent.footer:
            canvas.setFont(regular, 7)
            canvas.setFillGray(0.4)
            canvas.drawString(25 * mm, 7 * mm, patent.footer)
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=25 * mm, rightMargin=20 * mm, topMargin=25 * mm, bottomMargin=22 * mm,
        title=patent.title or "Übersetzung", author="", creator="patent-de",
    ).build(story + [Spacer(1, 1)], onFirstPage=decorate, onLaterPages=decorate)

    out = fitz.open("pdf", buf.getvalue())
    if source_pdf and drawing_pages:
        src = fitz.open(source_pdf)
        for p in drawing_pages:  # carry drawing sheets over unchanged
            out.insert_pdf(src, from_page=p, to_page=p)
        src.close()
    out.save(out_path, garbage=3, deflate=True)
    out.close()
