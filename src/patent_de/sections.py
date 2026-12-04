"""Turn raw text blocks into a structured patent: title, description, claims, abstract."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .extract import join_lines

# Fixed EN -> DE section headings. These are never sent to the model: the German
# wording is conventional (DPMA / EPO practice) and must be stable.
HEADINGS_DE = {
    "TECHNICAL FIELD": "Technisches Gebiet",
    "FIELD": "Technisches Gebiet",
    "FIELD OF THE INVENTION": "Technisches Gebiet",
    "FIELD OF THE DISCLOSURE": "Technisches Gebiet",
    "BACKGROUND": "Hintergrund der Erfindung",
    "BACKGROUND ART": "Stand der Technik",
    "PRIOR ART": "Stand der Technik",
    "BACKGROUND OF THE INVENTION": "Hintergrund der Erfindung",
    "BACKGROUND OF THE DISCLOSURE": "Hintergrund der Erfindung",
    "SUMMARY": "Kurzdarstellung der Erfindung",
    "SUMMARY OF THE INVENTION": "Kurzdarstellung der Erfindung",
    "SUMMARY OF THE DISCLOSURE": "Kurzdarstellung der Erfindung",
    "BRIEF SUMMARY": "Kurzdarstellung der Erfindung",
    "BRIEF DESCRIPTION OF THE DRAWINGS": "Kurze Beschreibung der Zeichnungen",
    "BRIEF DESCRIPTION OF DRAWINGS": "Kurze Beschreibung der Zeichnungen",
    "BRIEF DESCRIPTION OF THE FIGURES": "Kurze Beschreibung der Zeichnungen",
    "DETAILED DESCRIPTION": "Ausführliche Beschreibung",
    "DETAILED DESCRIPTION OF THE INVENTION": "Ausführliche Beschreibung der Erfindung",
    "DETAILED DESCRIPTION OF THE PREFERRED EMBODIMENTS": "Ausführliche Beschreibung der bevorzugten Ausführungsformen",
    "DETAILED DESCRIPTION OF EMBODIMENTS": "Ausführliche Beschreibung der Ausführungsformen",
    "DESCRIPTION OF EMBODIMENTS": "Beschreibung der Ausführungsformen",
    "CROSS-REFERENCE TO RELATED APPLICATIONS": "Querverweis auf verwandte Anmeldungen",
    "CROSS REFERENCE TO RELATED APPLICATIONS": "Querverweis auf verwandte Anmeldungen",
    "RELATED APPLICATIONS": "Verwandte Anmeldungen",
    "INDUSTRIAL APPLICABILITY": "Gewerbliche Anwendbarkeit",
    "EXAMPLES": "Beispiele",
    "LIST OF REFERENCE SIGNS": "Bezugszeichenliste",
    "LIST OF REFERENCE NUMERALS": "Bezugszeichenliste",
    "REFERENCE SIGNS LIST": "Bezugszeichenliste",
}

_CLAIMS_START = re.compile(
    r"^\s*(claims?|what is claimed is|what is claimed|we claim|i claim|the invention claimed is|patent claims)\s*:?\s*$",
    re.I,
)
_ABSTRACT_START = re.compile(r"^\s*abstract(\s+of\s+the\s+(disclosure|invention))?\s*:?\s*$", re.I)
_DESCRIPTION_START = re.compile(r"^\s*(description|specification)\s*:?\s*$", re.I)
_PARA_NUM = re.compile(r"^\s*\[\s*\d{3,5}\s*\]\s*")
_CLAIM_NUM = re.compile(r"^\s*(\d{1,3})\s*[.)]\s+(?=\S)")


@dataclass
class Block:
    kind: str  # "heading" | "para"
    text: str
    fixed_de: str | None = None  # set for headings with a conventional German form
    page: int = 0  # 1-based source page, 0 if unknown


@dataclass
class Patent:
    title: str = ""
    description: list[Block] = field(default_factory=list)
    claims: list[str] = field(default_factory=list)
    abstract: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    numbered: bool = False  # source paragraphs carried [0001]-style numbers
    title_page: int = 0
    claim_pages: list[int] = field(default_factory=list)
    abstract_pages: list[int] = field(default_factory=list)


def _norm_heading(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().strip(":").upper()


def _is_heading(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 90 or "\n" in t.strip() and len(t.splitlines()) > 2:
        return False
    if _norm_heading(t) in HEADINGS_DE:
        return True
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 4 and all(c.isupper() for c in letters) and not t.endswith(".")


def _split_claims(blocks: list[str], pages: list[int] | None = None) -> tuple[list[str], list[int]]:
    """Split claim paragraphs on sequential '1.', '2.', ...  Returns (claims, page of each claim).

    Paragraph breaks inside a claim (preamble / features / characterising part)
    are kept as newlines so the output can mirror the source layout.
    """
    pages = pages or [0] * len(blocks)
    claims: list[list[str]] = []
    claim_pages: list[int] = []
    expected = 1
    numbered = 0
    for para, page in zip(blocks, pages):
        para = join_lines(para)
        if not para:
            continue
        m = _CLAIM_NUM.match(para)
        if m and int(m.group(1)) == expected:
            claims.append([para[m.end():]])
            claim_pages.append(page)
            expected += 1
            numbered += 1
        elif claims:
            claims[-1].append(para)
        else:
            claims.append([para])  # unnumbered preamble; treat as claim 1
            claim_pages.append(page)
            expected = 2
    if not numbered:
        # Word auto-numbering is not part of the text: treat each paragraph as one claim.
        kept = [(join_lines(b), pg) for b, pg in zip(blocks, pages) if join_lines(b)]
        return [t for t, _ in kept], [pg for _, pg in kept]
    kept = [("\n".join(c), pg) for c, pg in zip(claims, claim_pages) if any(c)]
    return [t for t, _ in kept], [pg for _, pg in kept]


_DEPENDENT = re.compile(r"^\s*\d{1,3}[.)]\s+.*\bclaims?\s+\d", re.I)


def _starts_unheaded_claims(blocks: list[str], i: int, section: str) -> bool:
    """A '1. ...' paragraph that begins a claim set with no CLAIMS heading above it."""
    m = _CLAIM_NUM.match(blocks[i])
    if not m or int(m.group(1)) != 1:
        return False
    if section == "front":  # nothing recognised yet: a document that opens with claim 1
        return True
    return any(_DEPENDENT.match(b) for b in blocks[i + 1 : i + 60])


def _looks_like_title(text: str) -> bool:
    return (
        0 < len(text) <= 200
        and text[-1] not in ".;:,"
        and not _CLAIM_NUM.match(text)
        and not _PARA_NUM.match(text)
    )


def parse(blocks: list[str], pages: list[int] | None = None) -> Patent:
    """pages: optional 1-based source page per block, carried through for display."""
    p = Patent()
    blocks = [join_lines(b) for b in blocks]
    pages = pages if pages and len(pages) == len(blocks) else [0] * len(blocks)
    section = "front"
    claim_raw: list[str] = []
    claim_raw_pages: list[int] = []
    front: list[tuple[str, int]] = []

    for i, (text, page) in enumerate(zip(blocks, pages)):
        if _CLAIMS_START.match(text):
            section = "claims"
            continue
        if _ABSTRACT_START.match(text):
            section = "abstract"
            continue
        if _DESCRIPTION_START.match(text):
            section = "description"
            continue
        if section in ("front", "description") and _starts_unheaded_claims(blocks, i, section):
            section = "claims"

        if _is_heading(text):
            key = _norm_heading(text)
            if section == "front" and key not in HEADINGS_DE:
                front.append((text, page))  # all-caps line before the first known heading
                continue
            if key in HEADINGS_DE or section == "description":
                section = "description"
                p.description.append(Block("heading", text, HEADINGS_DE.get(key), page))
                continue

        if section == "front":
            front.append((text, page))
        elif section == "description":
            p.numbered = p.numbered or bool(_PARA_NUM.match(text))
            p.description.append(Block("para", _PARA_NUM.sub("", text), None, page))
        elif section == "claims":
            claim_raw.append(text)
            claim_raw_pages.append(page)
        elif section == "abstract":
            p.abstract.append(_PARA_NUM.sub("", text))
            p.abstract_pages.append(page)

    p.claims, p.claim_pages = _split_claims(claim_raw, claim_raw_pages)

    # The first line is a title only if it looks like one AND the document has patent
    # structure after it. Otherwise it is ordinary text and is kept as such.
    structured = bool(p.claims or p.abstract or any(b.kind == "heading" for b in p.description))
    if front and structured and _looks_like_title(front[0][0]):
        (p.title, p.title_page), front = front[0], front[1:]
    p.numbered = p.numbered or any(_PARA_NUM.match(t) for t, _ in front)
    p.description[0:0] = [Block("para", _PARA_NUM.sub("", t), None, pg) for t, pg in front]

    if not (p.description or p.claims or p.abstract or p.title):
        p.warnings.append("No text found in the document.")
    return p
