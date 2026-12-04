"""HTTP service: POST a PDF, get the German PDF back.

Documents are processed in a temp dir that is deleted after each request.
Nothing is logged except counts and timings.

Config (env): PATENT_DE_BACKEND=marian|llm, PATENT_DE_MARIAN_MODEL,
PATENT_DE_LLM_URL, PATENT_DE_LLM_MODEL, PATENT_DE_MAX_MB.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response

from .backends import get_backend
from .pipeline import translate_pdf

MAX_BYTES = int(os.environ.get("PATENT_DE_MAX_MB", "50")) * 1024 * 1024

app = FastAPI(title="patent-de", docs_url="/docs", redoc_url=None)
_lock = threading.Lock()  # one translation at a time; the model is the bottleneck


@lru_cache(maxsize=1)
def _backend():
    return get_backend(os.environ.get("PATENT_DE_BACKEND", "marian"))


@app.get("/healthz")
def healthz():
    return {"status": "ok", "backend": os.environ.get("PATENT_DE_BACKEND", "marian")}


@app.post("/translate", response_class=Response)
def translate(file: UploadFile = File(...), ocr: bool = False):
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "PDF too large")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "Not a PDF")

    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.pdf", Path(tmp) / "out.pdf"
        src.write_bytes(data)
        with _lock:
            res = translate_pdf(src, dst, _backend(), force_ocr=ocr)
        pdf = dst.read_bytes()

    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="translation.de.pdf"',
            "X-Patent-De-Stats": json.dumps(res.stats),
            "X-Patent-De-Warnings": str(len(res.warnings)),
        },
    )
