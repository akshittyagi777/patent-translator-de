# patent-translator-de

English patent PDF in → German patent PDF out. Runs entirely on your own hardware
with open-source models. No document text is sent to any third-party API.

**Status: working prototype.** The pipeline runs end to end. Translation quality with
the default small model is a *baseline*, not filing-grade — see [Quality](#quality).

## Quick start

```bash
uv sync
uv run python scripts/make_sample.py tests/fixtures/sample_en.pdf   # synthetic test patent
uv run patent-de translate tests/fixtures/sample_en.pdf -o out/sample.de.pdf --review out/review.json
```

The first run downloads the model (~300 MB) from Hugging Face. After that, set
`HF_HUB_OFFLINE=1` and the tool makes no network calls at all.

As a service:

```bash
uv run patent-de serve                       # http://127.0.0.1:8080
curl -F file=@patent.pdf http://127.0.0.1:8080/translate -o patent.de.pdf
```

## Windows: guided script

`translate.ps1` uses two fixed folders on the Desktop: it reads from `translation`
and writes to `Out` (both are created if missing). It lists the files, asks which
one to translate and what to call the output, and loops until you say stop.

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
| `src/patent_de/extract.py` | PDF text layer, OCR fallback, drawing-sheet detection |
| `src/patent_de/sections.py` | Finds title, headings, claims, abstract; fixed EN→DE heading table |
| `src/patent_de/backends/marian.py` | Small NMT model, CPU |
| `src/patent_de/backends/llm.py` | Any local OpenAI-compatible LLM server (Ollama, llama.cpp, vLLM) |
| `src/patent_de/glossary.yaml` | Patent terminology injected into the LLM prompt |
| `src/patent_de/pipeline.py` | Orchestration, post-edits, number/reference-sign check |
| `src/patent_de/render.py` | German-layout A4 PDF |
| `src/patent_de/server.py` | `POST /translate`, `GET /healthz` |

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

Measured on the synthetic sample only. The small model's output is readable but has
real errors, e.g. it rendered "comprising" as "bestehend aus" (*consisting of* — a
closed claim, legally different from the open "umfassend") and varied the term for
the same part between sentences. **Do not file its output without a patent
translator's review.**

Built-in safeguards:

- Section headings use a fixed table, never the model.
- Every segment is checked: all numbers (reference signs, claim back-references,
  values) in the English must appear in the German. Mismatches are printed as warnings.
- `--review out.json` writes EN/DE segment pairs for proofreading.
- Every page footer says "Maschinelle Übersetzung – nicht geprüft".

Next steps, in order of expected payoff:

1. Stand up the `llm` backend and compare against `marian`.
2. Build an eval set from granted EP patents (EP-B1 publications carry the claims in
   English, German and French — free human reference translations) and score both.
3. Grow `glossary.yaml` per technical field.
4. If quality still falls short: fine-tune on EN–DE patent parallel data.

## Known limits

- Tested on a clean single-column PDF. Real US two-column grants with a
  bibliographic front page and line numbers will need extraction work.
- Text inside drawings is not translated; drawing sheets are copied as-is.
- Formulae, tables and chemical structures are treated as plain text.
- OCR path (`--ocr`) is implemented but not yet tested on a real scan.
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
- The server keeps uploads in a temp directory deleted after each request and logs no content.
- `.gitignore` excludes all PDFs except test fixtures, so real patents are not committed.

## Licences

PyMuPDF is AGPL-3.0 (or commercial). Fine for internal use; if this is ever offered
as a service to third parties, buy a licence or swap the PDF library.

## Tests

```bash
uv run pytest
```

Tests use a fake backend and need no model download.
