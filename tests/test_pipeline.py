"""Offline tests: a fake backend stands in for the model."""

import sys
from pathlib import Path

import pymupdf as fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import make_sample  # noqa: E402

from patent_de.backends.llm import assert_private
from patent_de.extract import extract
from patent_de.pipeline import translate_pdf
from patent_de.sections import parse
from patent_de.split import split_clauses, split_sentences


class Fake:
    name = "fake"

    def translate(self, texts, kind="description"):
        return [f"DE<{t}>" for t in texts]


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    p = tmp_path_factory.mktemp("s") / "sample_en.pdf"
    make_sample.main(str(p))
    return p


def test_parse_structure(sample):
    ex = extract(sample)
    pat = parse(ex.blocks)
    assert pat.title.startswith("BICYCLE BRAKE")
    assert len(pat.claims) == 3
    assert pat.claims[1].startswith("The brake assembly of claim 1")
    assert len(pat.abstract) == 1
    heads = [b for b in pat.description if b.kind == "heading"]
    assert [h.fixed_de for h in heads][:2] == ["Technisches Gebiet", "Hintergrund der Erfindung"]
    assert not any(b.text.startswith("[0") for b in pat.description)
    assert len(ex.drawing_pages) == 1
    assert not pat.warnings


def test_end_to_end(sample, tmp_path):
    out = tmp_path / "out.pdf"
    res = translate_pdf(sample, out, Fake(), review_json=tmp_path / "r.json")
    text = "\n".join(p.get_text() for p in fitz.open(out))
    for needle in ("Beschreibung", "Patentansprüche", "Zusammenfassung", "[0001]", "Kurze Beschreibung der Zeichnungen"):
        assert needle in text
    assert res.stats["claims"] == 3 and res.stats["drawing_pages"] == 1
    assert fitz.open(out).page_count >= 4  # description, claims, abstract, drawing sheet
    assert (tmp_path / "r.json").exists()


def test_number_check_flags_dropped_reference_sign(sample, tmp_path):
    class Drops(Fake):
        def translate(self, texts, kind="description"):
            return [t.replace("14", "") for t in texts]

    res = translate_pdf(sample, tmp_path / "o.pdf", Drops())
    assert any("numbers differ" in w for w in res.warnings)


def test_split():
    s = split_sentences("Referring to FIG. 1, a device 10 is shown. It has, e.g. a lid. Done.")
    assert len(s) == 3
    assert len(split_clauses("A device, comprising: a lid; and a base.")) == 3


def test_llm_refuses_public_host():
    assert_private("http://127.0.0.1:11434/v1")
    with pytest.raises(PermissionError):
        assert_private("http://8.8.8.8/v1")


# ---- DOCX + UI API -------------------------------------------------------

@pytest.fixture(scope="module")
def sample_docx(tmp_path_factory):
    import re

    from docx import Document

    d = Document()
    for kind, text in make_sample.DOC:
        if kind != "b":
            # Word auto-numbers claims, so the "1." is not in the paragraph text
            d.add_paragraph(re.sub(r"^\d+\. ", "", text) if kind == "p" else text)
    p = tmp_path_factory.mktemp("d") / "sample_en.docx"
    d.save(str(p))
    return p


def test_docx_in_docx_out_and_live_progress(sample_docx, tmp_path):
    from docx import Document

    from patent_de.pipeline import translate_document, write_output

    seen = []

    def progress(done, total, tr):
        seen.append((done, total, sum(bool(s.de) for s in tr.segments)))

    tr = translate_document(sample_docx, Fake(), progress=progress)
    assert sum(s.kind == "claim" for s in tr.segments) == 3
    assert seen[0][0] == 0 and seen[-1][0] == seen[-1][1]
    assert [s[2] for s in seen] == sorted(s[2] for s in seen) and seen[0][2] < seen[-1][2]  # fills in gradually

    out = tmp_path / "o.docx"
    write_output(tr, out, edits={0: "Mein Titel"})
    texts = [p.text for p in Document(str(out)).paragraphs]
    assert "Mein Titel" in texts and "Patentansprüche" in texts and "Zusammenfassung" in texts
    write_output(tr, tmp_path / "o.pdf")
    pdf_text = "\n".join(p.get_text() for p in fitz.open(tmp_path / "o.pdf"))
    assert "Maschinelle" not in pdf_text  # no model footer


def test_ui_api(sample, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from patent_de import server

    monkeypatch.setattr(server, "_backend", lambda: Fake())
    c = TestClient(server.app)
    assert "Patent Translator" in c.get("/").text
    assert c.post("/api/jobs", files={"file": ("x.txt", b"hello")}).status_code == 400
    job = c.post("/api/jobs", files={"file": ("my patent.pdf", sample.read_bytes())}).json()["id"]
    for _ in range(100):
        j = c.get(f"/api/jobs/{job}").json()
        if j["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert j["status"] == "done" and all(s["de"] for s in j["segments"])
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK")):
        r = c.post(f"/api/jobs/{job}/download/{fmt}", json={"edits": {"0": "Neu"}})
        assert r.status_code == 200 and r.content.startswith(magic)
        assert f'my_patent.de.{fmt}' in r.headers["content-disposition"]


# ---- real-world layouts ---------------------------------------------------

def test_claims_only_double_spaced_pdf(tmp_path):
    """No title, no headings, every visual line its own PDF block."""
    import make_claims_sample

    from patent_de.pipeline import translate_document, write_output

    src = tmp_path / "claims.pdf"
    make_claims_sample.main(str(src))
    pat = parse(extract(src).blocks)
    assert pat.title == "" and not pat.description and not pat.numbered
    assert len(pat.claims) == 8
    lines = pat.claims[0].split("\n")  # layout of claim 1 is kept
    assert lines[1] == "a caliper housing (3); and" and "characterised in that" in lines
    assert lines[2].endswith("of the pad carrier (4);")  # wrapped lines were re-joined

    tr = translate_document(src, Fake())
    write_output(tr, tmp_path / "o.pdf")
    text = "\n".join(p.get_text() for p in fitz.open(tmp_path / "o.pdf"))
    assert "Patentansprüche" in text and "Beschreibung" not in text and "[0001]" not in text


def test_first_line_is_not_assumed_to_be_title():
    pat = parse(["This is an ordinary sentence that opens a document.", "Another paragraph follows it."])
    assert pat.title == "" and [b.text for b in pat.description][0].startswith("This is an ordinary")
    pat = parse(["Nozzle for hydrogen injection", "1. A nozzle comprising a housing.", "2. The nozzle of claim 1."])
    assert pat.title == "Nozzle for hydrogen injection" and len(pat.claims) == 2


def test_marian_never_sends_wordless_pieces_to_model():
    from patent_de.backends.marian import MarianBackend

    be = MarianBackend.__new__(MarianBackend)  # no model load
    be._n_tokens = lambda t: len(t.split())
    be._translate_pieces = lambda pieces: [f"DE<{p}>" for p in pieces]
    out = be.translate(["2. The device.\ncharacterised in that\n(3);"], kind="claim")[0].split("\n")
    assert out[0].startswith("2. DE<") and out[1] == "dadurch gekennzeichnet, dass" and out[2] == "(3);"
