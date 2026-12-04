"""Generate a synthetic English patent PDF for testing (no real patent data)."""

import sys
from pathlib import Path

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate
from reportlab.graphics.shapes import Drawing, Rect, String, Line

S = getSampleStyleSheet()
H, B = S["Heading3"], S["BodyText"]

DOC = [
    ("h", "BICYCLE BRAKE ASSEMBLY WITH SELF-ADJUSTING PAD CARRIER"),
    ("h", "TECHNICAL FIELD"),
    ("p", "[0001] The present disclosure relates generally to bicycle components and, more particularly, to a "
          "disc brake assembly having a pad carrier that automatically compensates for pad wear."),
    ("h", "BACKGROUND"),
    ("p", "[0002] Conventional disc brakes for bicycles comprise a caliper housing, a pair of brake pads and a "
          "hydraulic piston. As the brake pads wear, the lever travel increases, which requires manual "
          "re-adjustment by the rider. Known solutions, e.g. those using threaded adjusters, are heavy and "
          "prone to contamination."),
    ("h", "SUMMARY"),
    ("p", "[0003] According to a first aspect, a brake assembly is provided comprising a caliper housing, a pad "
          "carrier slidably mounted in the caliper housing, and a ratchet mechanism configured to advance the "
          "pad carrier towards a brake disc when a clearance exceeds a predetermined threshold."),
    ("h", "BRIEF DESCRIPTION OF THE DRAWINGS"),
    ("p", "[0004] FIG. 1 is a schematic cross-sectional view of a brake assembly according to an embodiment."),
    ("h", "DETAILED DESCRIPTION"),
    ("p", "[0005] Referring to FIG. 1, a brake assembly 10 includes a caliper housing 12 and a pad carrier 14. "
          "The pad carrier 14 supports a brake pad 16 that faces a brake disc 18. A ratchet mechanism 20 is "
          "arranged between the caliper housing 12 and the pad carrier 14."),
    ("p", "[0006] In operation, a piston 22 presses the pad carrier 14 against the brake disc 18. If the "
          "clearance between the brake pad 16 and the brake disc 18 exceeds 0.3 mm, the ratchet mechanism 20 "
          "advances by one tooth, whereby the clearance is restored to its nominal value."),
    ("b", ""),
    ("h", "CLAIMS"),
    ("p", "What is claimed is:"),
    ("p", "1. A brake assembly for a bicycle, comprising: a caliper housing; a pad carrier slidably mounted in "
          "the caliper housing and supporting a brake pad; and a ratchet mechanism arranged between the caliper "
          "housing and the pad carrier, wherein the ratchet mechanism is configured to advance the pad carrier "
          "towards a brake disc when a clearance between the brake pad and the brake disc exceeds a "
          "predetermined threshold."),
    ("p", "2. The brake assembly of claim 1, wherein the predetermined threshold is 0.3 mm."),
    ("p", "3. The brake assembly of claim 1 or 2, further comprising a hydraulic piston configured to press the "
          "pad carrier against the brake disc."),
    ("b", ""),
    ("h", "ABSTRACT"),
    ("p", "A brake assembly for a bicycle comprises a caliper housing, a pad carrier supporting a brake pad, and "
          "a ratchet mechanism. The ratchet mechanism advances the pad carrier towards a brake disc when a "
          "clearance exceeds a predetermined threshold, thereby compensating for pad wear."),
    ("b", ""),
]


def main(out: str) -> None:
    story = []
    for kind, text in DOC:
        story.append(PageBreak() if kind == "b" else Paragraph(text, H if kind == "h" else B))
    d = Drawing(400, 300)
    d.add(Rect(60, 80, 220, 140, fillColor=None, strokeWidth=1.5))
    d.add(Rect(120, 110, 60, 80, fillColor=None))
    d.add(Line(300, 60, 300, 240, strokeWidth=3))
    for x, y, t in [(50, 230, "12"), (140, 200, "14"), (190, 150, "16"), (310, 240, "18"), (180, 40, "FIG. 1")]:
        d.add(String(x, y, t, fontSize=12))
    story.append(d)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(out, pagesize=LETTER).build(story)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/sample_en.pdf")
