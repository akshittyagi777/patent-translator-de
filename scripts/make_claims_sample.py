"""Synthetic claims-only PDF: no title, no headings, double-spaced, justified,
features as separate indented paragraphs. Mirrors how claim sets are often filed."""

import sys
from pathlib import Path

from reportlab.lib.enums import TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate

BASE = ParagraphStyle("b", fontName="Times-Roman", fontSize=12, leading=26, alignment=TA_JUSTIFY)
IND = ParagraphStyle("i", parent=BASE, leftIndent=36)

CLAIMS = [
    (BASE, "1. A brake assembly (1) for slowing a wheel of a bicycle (2), the brake assembly (1)"),
    (BASE, "comprising:"),
    (IND, "a caliper housing (3); and"),
    (IND, "a pad carrier (4) slidably mounted within the caliper housing (3), the pad carrier (4) "
          "supporting a brake pad (5) that faces a brake disc (6) and being movable between a rest "
          "position and a braking position, and comprising at least one first guide groove (7) "
          "extending along an outer surface of the pad carrier (4);"),
    (BASE, "characterised in that"),
    (BASE, "the at least one first guide groove (7) is configured to engage a ratchet mechanism (8) "
           "arranged between the caliper housing (3) and the pad carrier (4), thereby causing the pad "
           "carrier (4) to advance towards the brake disc (6) when a clearance between the brake pad "
           "(5) and the brake disc (6) exceeds a predetermined threshold;"),
    (BASE, "wherein the ratchet mechanism (8) advances by exactly one tooth per actuation."),
    (BASE, "2. The brake assembly (1) according to claim 1, wherein the predetermined threshold is "
           "between 0.2 mm and 0.4 mm, and wherein the ratchet mechanism (8) comprises a spring-loaded "
           "pawl (9) which is biased against a toothed rack (10) formed on the pad carrier (4)."),
    (BASE, "3. The brake assembly (1) according to claim 1 or claim 2, further comprising a hydraulic "
           "piston (11) configured to press the pad carrier (4) against the brake disc (6)."),
] + [
    (BASE, f"{n}. The brake assembly (1) according to any one of the preceding claims, wherein the "
           f"caliper housing (3) comprises {n} cooling fins (12) arranged on an outer surface thereof "
           "and extending substantially parallel to a rotational axis of the brake disc (6).")
    for n in range(4, 9)
]


def main(out: str) -> None:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(out, pagesize=A4).build([Paragraph(t, st) for st, t in CLAIMS])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "out/claims_only_en.pdf")
