"""Synthetic PDF laid out like a published patent application: bibliographic front
page with (54)/(57) fields, two text columns, running header, column numbers,
line numbers in the gutter, page numbers. No real patent data."""

import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

W, H = A4
FONT, SIZE, LEAD = "Times-Roman", 9, 11
COL_W, LEFT, RIGHT, TOP, BOTTOM = 215, 70, 318, H - 70, 70

# a distinct made-up word per paragraph, so that no two text lines are identical
W2 = [a + b for a in ("ka", "lo", "mi", "nu", "pe", "ra", "so", "ti") for b in ("ban", "del", "fim", "gor", "hux", "jal", "kep", "lun")]

BODY = [
    ("h", "Description"),
    ("h", "TECHNICAL FIELD"),
    ("p", "[0001] The present disclosure relates to bicycle components and, more particularly, to a disc brake "
          "assembly having a pad carrier that automatically compensates for wear of the brake pad over time."),
    ("h", "BACKGROUND"),
] + [
    ("p", f"[{n:04d}] In variant {W2[n]} conventional disc brakes for bicycles comprise a caliper housing {n}, a pair "
          f"of {W2[n]} brake pads and a hydraulic piston. As the {W2[n]} brake pads wear, the lever travel of variant "
          f"{W2[n]} increases, which requires manual {W2[n]} re-adjustment by the rider. Known {W2[n]} solutions "
          f"using threaded adjusters of type {W2[n]} are heavy and prone to contamination by dirt.")
    for n in range(2, 60)
] + [
    ("h", "Claims"),
    ("p", "1. A brake assembly for a bicycle, comprising:"),
    ("p", "a caliper housing; and"),
    ("p", "a pad carrier slidably mounted in the caliper housing and supporting a brake pad."),
    ("p", "2. The brake assembly of claim 1, wherein the pad carrier comprises a guide groove."),
    ("p", "3. The brake assembly of any one of the preceding claims, further comprising a hydraulic piston."),
]


def main(out: str) -> None:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(out, pagesize=A4)

    # --- front page
    c.setFont(FONT, SIZE)
    y = H - 80
    for code, text in (("(19)", "Example Patent Office"), ("(11)", "EP 0 000 000 A1"),
                       ("(12)", "EUROPEAN PATENT APPLICATION"), ("(43)", "Date of publication: 01.01.2020"),
                       ("(21)", "Application number: 00000000.0"), ("(71)", "Applicant: Example GmbH"),
                       ("(54)", "BRAKE ASSEMBLY WITH SELF-ADJUSTING PAD CARRIER")):
        c.drawString(LEFT, y, f"{code} {text}")
        y -= 2 * LEAD
    abstract = ("(57) A brake assembly for a bicycle comprises a caliper housing, a pad carrier supporting a brake "
                "pad, and a ratchet mechanism which advances the pad carrier towards a brake disc when a clearance "
                "exceeds a predetermined threshold, thereby compensating for pad wear.")
    y -= LEAD
    for line in simpleSplit(abstract, FONT, SIZE, W - 2 * LEFT):
        c.drawString(LEFT, y, line)
        y -= LEAD
    c.showPage()

    # --- two-column body
    lines = []  # (kind, text)
    for kind, text in BODY:
        font = "Times-Bold" if kind == "h" else FONT
        lines += [(kind, ln, font) for ln in simpleSplit(text, font, SIZE, COL_W)] + [("gap", "", FONT)]
    page, col, y, col_no = 2, 0, TOP, 1

    def furniture():
        c.setFont(FONT, SIZE)
        c.drawCentredString(W / 2, H - 40, "EP 0 000 000 A1")
        c.drawCentredString(LEFT + COL_W / 2, H - 40, str(col_no))
        c.drawCentredString(RIGHT + COL_W / 2, H - 40, str(col_no + 1))
        c.drawCentredString(W / 2, 40, str(page))
        for k in range(5, 60, 5):  # line numbers in the gutter
            c.drawCentredString((LEFT + COL_W + RIGHT) / 2, TOP - (k - 1) * LEAD, str(k))

    furniture()
    for kind, text, font in lines:
        if y < BOTTOM:
            if col == 0:
                col, y = 1, TOP
            else:
                c.showPage()
                page, col, y, col_no = page + 1, 0, TOP, col_no + 2
                furniture()
        if kind != "gap":
            c.setFont(font, SIZE)
            c.drawString(LEFT if col == 0 else RIGHT, y, text)
            y -= LEAD
        else:
            y -= LEAD * 0.8
    c.save()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "out/published_en.pdf")
