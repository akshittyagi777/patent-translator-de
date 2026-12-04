# patent-translator-de

English patent (PDF or Word) in → German patent (PDF or Word) out, with a local web UI
for side-by-side review. Runs entirely on your own hardware
with open-source models. No document text is sent to any third-party API.

**Status: working prototype.** The pipeline runs end to end. Translation quality with
the default small model is a *baseline*, not filing-grade — see [Quality](#quality).

## Use the UI

```bash
uv sync
uv run patent-de ui
```

This opens the translator in your browser (served from `127.0.0.1` only). Drop in a
PDF or `.docx`; English and German appear side by side and the German fills in passage
by passage as it is translated. For PDFs each source page is shown as its own sheet, so
you can find your place against the original. Click any German text to correct it, then download the
result as PDF or Word — downloads include your corrections. Stop it with Ctrl+C.

If the model is already downloaded, `ui` switches to offline mode automatically and
makes no network calls.

## Command line

```bash
uv sync
uv run python scripts/make_sample.py tests/fixtures/sample_en.pdf   # synthetic test patent
uv run patent-de translate tests/fixtures/sample_en.pdf -o out/sample.de.pdf --review out/review.json
```

The first run downloads the model (~300 MB) from Hugging Face. After that, set
`HF_HUB_OFFLINE=1` and the tool makes no network calls at all.

Input may be `.pdf` or `.docx`; the output format follows the `-o` extension.

As a service without opening a browser:

```bash
uv run patent-de serve                       # http://127.0.0.1:8080
curl -F file=@patent.pdf http://127.0.0.1:8080/translate -o patent.de.pdf
```

## Windows: guided script

`translate.ps1` uses two fixed folders on the Desktop: it reads from `translation`
and writes to `Out` (both are created if missing). It lists the files, asks which
one to translate and what to call the output, and loops until you say stop. Input can
be PDF or Word; end the output name with `.docx` to get Word instead of PDF.

```powershell
powershell -ExecutionPolicy Bypass -File .\translate.ps1
```

Run it from inside the project folder. `-ExecutionPolicy Bypass` is needed because
Windows blocks unsigned scripts by default; it applies to this one run only.

## Checking a new machine

After `uv sync`, run the preflight check. It runs the tests, translates the sample
PDF, repeats the translation with the model hub blocked, and prints
`READY FOR DEMO` or the step that failed.

```bash
uv run python scripts/preflight.py
```

It writes `preflight_report.txt` (machine details, timings, errors — no document
text) that can be sent back for debugging.

## How it works

```
PDF ──extract──▶ text blocks ──parse──▶ title / description / claims / abstract
    (PyMuPDF,                (sections.py)
     Tesseract OCR                 │
     for scans)                    ▼
                         translate (local model)
                                   │
                                   ▼
        German patent PDF: Beschreibung [0001]… · Patentansprüche · Zusammenfassung
        + original drawing sheets appended unchanged
```

| File | Job |
|---|---|
| `src/patent_de/extract.py` | PDF text layer or OCR; removes page furniture, orders columns, rebuilds paragraphs |
| `src/patent_de/sections.py` | Finds title, headings, claims, abstract; fixed EN→DE heading table |
| `src/patent_de/backends/marian.py` | Small NMT model, CPU |
| `src/patent_de/backends/llm.py` | Any local OpenAI-compatible LLM server (Ollama, llama.cpp, vLLM) |
| `src/patent_de/glossary.yaml` | Patent terminology injected into the LLM prompt |
| `src/patent_de/docx_io.py` | Word input and output |
| `src/patent_de/pipeline.py` | Aligned EN/DE segments, post-edits, number/reference-sign check |
| `src/patent_de/render.py` | German-layout A4 PDF |
| `src/patent_de/server.py` | UI at `/`, job API under `/api/jobs`, one-shot `POST /translate` |
| `src/patent_de/ui.html` | The UI: one self-contained page, no CDN or external assets |

## Backends

| | `marian` (default) | `llm` |
|---|---|---|
| Model | `Helsinki-NLP/opus-mt-en-de` (~300 MB) | whatever you serve locally, e.g. a 12–27B instruction model |
| Hardware | any CPU, 4 GB RAM. Fine on an old ThinkPad | GPU with 16–24 GB VRAM, or Apple Silicon; CPU-only is very slow |
| Speed | seconds per page on CPU | depends on model/GPU |
| Patent style, term consistency | weak | much better: translates whole claims, follows the glossary |
| Tested here | yes | **not yet** — code path written, no local LLM server was installed |

LLM backend:

```bash
ollama pull gemma3:12b        # one-time download; pick any open-weights model
uv run patent-de translate patent.pdf --backend llm --model gemma3:12b
```

The LLM backend **refuses any URL that resolves to a public IP** and ignores proxy
environment variables, so a typo cannot send a patent to a hosted API. `--allow-remote`
overrides this for an endpoint you control.

Check each model's licence before commercial use (some translation-tuned models are
non-commercial).

## Quality

The default model is small and general-purpose. Its output is a readable first draft,
**not filing-grade**: a patent translator must review it against the source.

What is done to keep it honest:

- **Fixed wording is not left to the model.** Section headings, "characterised in that"
  → "dadurch gekennzeichnet, dass", and claim preambles ending in "comprising:" →
  ", umfassend:" are produced by rule.
- **Wording the model gets wrong consistently is rewritten before translation**
  (`backends/marian.py`): "comprising" is routed so it never becomes "bestehend aus"
  (which would close the claim); "disposed" so it does not become "entsorgt";
  "the device of claim 1" so it becomes "nach Anspruch 1"; "any one of the preceding
  claims" via a placeholder.
- **Invented or degenerate output is caught.** A piece with no words in it (a bare "2.")
  is never sent to the model. Every translated piece is checked for runaway repetition,
  dotted garbage and implausible length; a failing piece is retried and, if still bad,
  **left in English and flagged** rather than shown as fluent but invented German.
- **Numbers must survive.** Reference signs, claim back-references and values in the
  English must appear in the German; mismatches are flagged per segment.
- **Closed wording is flagged** if "bestehend aus" appears where the source said
  "comprising".
- The UI highlights flagged segments and lets a reviewer correct the German before
  download; `--review out.json` writes the EN/DE pairs.

The output carries no "machine translation" marking, so nothing in the file itself
tells a reader it has not been reviewed.

### What it was tested on

Besides the synthetic fixtures in `scripts/`, the pipeline was run end to end on five
public patent PDFs of different layouts (US grants, a US application, an EP application,
a scanned PCT application). On the final run no invented sentences were found; remaining
flags were dropped numbers and one garbled piece left in English. Terminology choices,
word order in long claims and consistency of terms across a document remain weak with
this model.

Next steps, in order of expected payoff:

1. Stand up the `llm` backend and compare against `marian`.
2. Build an eval set from granted EP patents (EP-B1 publications carry the claims in
   English, German and French — free human reference translations) and score both.
3. Grow `glossary.yaml` per technical field.
4. If quality still falls short: fine-tune on EN–DE patent parallel data.

## Known limits

- **Published patents (two columns):** handled. Bibliographic front pages, running
  headers, page and column numbers, line numbers in the margin or gutter, drawing sheets
  and trailing search reports are removed; columns are read left then right. The title
  and abstract are taken from the front page fields (54) and (57) when the body has none.
  Tables and formulae inside two-column text still come out as plain text in reading
  order and are often garbled.
- **Scans:** OCR runs locally through Tesseract with word positions, so scans get the same
  layout handling. OCR errors in the source pass straight into the translation.
- **Text layers with lost hyphens** (common in US grant PDFs): words broken across lines
  are re-joined only when the joined word occurs elsewhere in the document.
- Structure is detected, not assumed: a first line is treated as the title only if it
  looks like one and patent sections follow; a document that opens with "1. ..." is
  read as a claim set.
- Output never carries paragraph numbers or line numbers; `[0001]`-style numbers and
  margin line numbers in the source are dropped.
- Line breaks inside a claim (preamble / features / characterising part) are kept.
- Text inside drawings is not translated; drawing sheets are copied as-is into PDF
  output only (Word output has no drawings).
- Word input: tables, images and text boxes are skipped (a warning says how many tables).
- Output is a clean German-layout document, not a layout-preserving copy of the input.

## Deployment

Docker (image and compose file are written but **not yet built/tested**):

```bash
docker compose up --build translator
```

Model weights are baked into the image; the container runs with
`HF_HUB_OFFLINE=1` on a Docker network with no internet route.

AWS, if you go that way (approximate on-demand prices, check current pricing):

| Setup | Instance | ~Cost |
|---|---|---|
| `marian`, CPU | c7i.xlarge (4 vCPU, 8 GB) | ~$0.20/h, ~$150/month always-on |
| `llm`, GPU | g5.xlarge (A10G, 24 GB VRAM) | ~$1.00–1.30/h, ~$750–950/month always-on |

Use `eu-central-1` (Frankfurt) for EU data residency, a private subnet with no NAT
gateway, access through SSM or a VPN, and an encrypted EBS volume. Stop the GPU
instance when idle — that is the main cost lever.

A cloud VM is "on-prem" only in the sense that no third-party *model API* sees the
data; the documents still sit on AWS infrastructure. For unpublished applications,
confirm that is acceptable to whoever owns the confidentiality obligation.

## Privacy properties

- No telemetry, no external API calls at inference time.
- The server keeps uploads in a temp directory, deleted when the job is evicted (it keeps
  the last 5) or the server stops, and logs no content.
- `.gitignore` excludes all PDFs except test fixtures, so real patents are not committed.

## Licences

PyMuPDF is AGPL-3.0 (or commercial). Fine for internal use; if this is ever offered
as a service to third parties, buy a licence or swap the PDF library.

## Tests

```bash
uv run pytest
```

Tests use a fake backend and need no model download.
