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
