"""Local web UI + HTTP API.

  GET  /                              the UI (single self-contained page, no CDN)
  POST /api/jobs                      upload a PDF or DOCX, start translating
  GET  /api/jobs/{id}                 progress, then aligned EN/DE segments
  POST /api/jobs/{id}/download/{fmt}  fmt = pdf | docx; body may carry edited German
  POST /translate                     one-shot: PDF/DOCX in, German PDF out

Uploads live in a temp directory that is deleted when the job is evicted or the
server stops. Nothing is logged except counts and timings.

Config (env): PATENT_DE_BACKEND=marian|llm, PATENT_DE_MARIAN_MODEL,
PATENT_DE_LLM_URL, PATENT_DE_LLM_MODEL, PATENT_DE_MAX_MB.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response

from .backends import get_backend
from .pipeline import Translation, translate_document, write_output

MAX_BYTES = int(os.environ.get("PATENT_DE_MAX_MB", "50")) * 1024 * 1024
MAX_JOBS = 5  # finished jobs kept in memory; oldest is evicted
MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

app = FastAPI(title="patent-de", docs_url="/docs", redoc_url=None)
_model_lock = threading.Lock()  # one translation at a time; the model is the bottleneck
_jobs_lock = threading.Lock()


@dataclass
class Job:
    id: str
    filename: str
    dir: Path
    status: str = "queued"  # queued | loading | translating | done | error
    done: int = 0
    total: int = 0
    error: str = ""
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    tr: Translation | None = None


_jobs: dict[str, Job] = {}


@lru_cache(maxsize=1)
def _backend():
    return get_backend(os.environ.get("PATENT_DE_BACKEND", "marian"))


def _sniff(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File too large")
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK"):
        return "docx"
    raise HTTPException(400, "Please upload a PDF or a Word (.docx) file")


def _evict() -> None:
    with _jobs_lock:
        finished = sorted((j for j in _jobs.values() if j.status in ("done", "error")), key=lambda j: j.started)
        while len(finished) > MAX_JOBS:
            j = finished.pop(0)
            shutil.rmtree(j.dir, ignore_errors=True)
            _jobs.pop(j.id, None)


@atexit.register
def _cleanup() -> None:
    for j in list(_jobs.values()):
        shutil.rmtree(j.dir, ignore_errors=True)


def _run(job: Job, src: Path, ocr: bool) -> None:
    try:
        with _model_lock:
            job.status = "loading"
            backend = _backend()
            job.status = "translating"

            def progress(done: int, total: int, tr: Translation) -> None:
                job.done, job.total, job.tr = done, total, tr  # expose partial results

            job.tr = translate_document(src, backend, force_ocr=ocr, progress=progress)
        job.status = "done"
    except Exception as e:  # noqa: BLE001
        job.error = f"{type(e).__name__}: {e}"
        job.status = "error"
    finally:
        job.finished = time.time()
        _evict()


@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "ui.html").read_text(encoding="utf-8")


@app.get("/healthz")
def healthz():
    return {"status": "ok", "backend": os.environ.get("PATENT_DE_BACKEND", "marian")}


@app.post("/api/jobs")
def create_job(file: UploadFile = File(...), ocr: bool = False):
    data = file.file.read(MAX_BYTES + 1)
    kind = _sniff(data)
    job = Job(id=uuid.uuid4().hex[:12], filename=file.filename or f"document.{kind}",
              dir=Path(tempfile.mkdtemp(prefix="patent-de-")))
    src = job.dir / f"in.{kind}"
    src.write_bytes(data)
    with _jobs_lock:
        _jobs[job.id] = job
    threading.Thread(target=_run, args=(job, src, ocr), daemon=True).start()
    return {"id": job.id}


def _get(job_id: str) -> Job:
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job (the server may have been restarted)")
    return job


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = _get(job_id)
    out = {
        "id": job.id,
        "filename": job.filename,
        "status": job.status,
        "done": job.done,
        "total": job.total,
        "error": job.error,
        "elapsed": round((job.finished or time.time()) - job.started, 1),
    }
    if job.tr:  # available while translating: untranslated segments have an empty "de"
        out["segments"] = [asdict(s) for s in job.tr.segments]
        out["numbered"] = job.tr.numbered
    if job.status == "done" and job.tr:
        out.update(warnings=job.tr.warnings, stats=job.tr.stats)
    return out


@app.post("/api/jobs/{job_id}/download/{fmt}", response_class=Response)
def download(job_id: str, fmt: str, payload: dict = Body(default={})):
    job = _get(job_id)
    if fmt not in MEDIA:
        raise HTTPException(400, "Format must be pdf or docx")
    if job.status != "done" or not job.tr:
        raise HTTPException(409, "Translation is not finished")
    edits = {int(k): str(v) for k, v in (payload.get("edits") or {}).items()}
    out = job.dir / f"out-{uuid.uuid4().hex[:6]}.{fmt}"
    write_output(job.tr, out, edits)
    data = out.read_bytes()
    out.unlink(missing_ok=True)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(job.filename).stem).strip("_") or "translation"
    return Response(data, media_type=MEDIA[fmt],
                    headers={"Content-Disposition": f'attachment; filename="{stem}.de.{fmt}"'})


@app.post("/translate", response_class=Response)
def translate(file: UploadFile = File(...), ocr: bool = False):
    data = file.file.read(MAX_BYTES + 1)
    kind = _sniff(data)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / f"in.{kind}", Path(tmp) / "out.pdf"
        src.write_bytes(data)
        with _model_lock:
            tr = translate_document(src, _backend(), force_ocr=ocr)
        write_output(tr, dst)
        pdf = dst.read_bytes()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="translation.de.pdf"',
            "X-Patent-De-Stats": json.dumps(tr.stats),
            "X-Patent-De-Warnings": str(len(tr.warnings)),
        },
    )
