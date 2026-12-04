"""Pre-demo check. Run on the target machine:

    uv run python scripts/preflight.py

Prints PASS/FAIL per step and writes preflight_report.txt (contains no document
text - safe to send back). Needs internet only the first time (model download).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "preflight_report.txt"
lines: list[str] = []
failed: list[str] = []


def log(msg: str = "") -> None:
    print(msg, flush=True)
    lines.append(msg)


def step(name: str, required: bool = True):
    def deco(fn):
        t0 = time.time()
        try:
            detail = fn() or ""
            log(f"[PASS] {name} ({time.time() - t0:.1f}s) {detail}")
        except Exception as e:  # noqa: BLE001
            tag = "FAIL" if required else "WARN"
            log(f"[{tag}] {name}: {type(e).__name__}: {e}")
            lines.append(traceback.format_exc())
            if required:
                failed.append(name)
        return fn

    return deco


def translate_sample(out: Path, offline: bool) -> str:
    """Run the real CLI in a subprocess, exactly as in the demo."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if offline:
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    sample = out.parent / "sample_en.pdf"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_sample.py"), str(sample)], check=True, env=env)
    res = subprocess.run(
        [sys.executable, "-m", "patent_de.cli", "translate", str(sample), "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout)[-1500:])

    import pymupdf

    doc = pymupdf.open(out)
    text = "\n".join(p.get_text() for p in doc)
    for needle in ("Beschreibung", "Patentansprüche", "Zusammenfassung", "[0001]"):
        if needle not in text:
            raise RuntimeError(f"output PDF is missing {needle!r}")
    if doc.page_count < 4:
        raise RuntimeError(f"expected >= 4 pages, got {doc.page_count}")
    return f"-> {doc.page_count} pages"


def main() -> int:
    log(f"patent-de preflight  {time.strftime('%Y-%m-%d %H:%M')}")
    log(f"OS: {platform.platform()}  Python: {platform.python_version()}  CPU cores: {os.cpu_count()}")
    try:
        import psutil  # optional

        log(f"RAM: {psutil.virtual_memory().total / 2**30:.1f} GB")
    except ImportError:
        pass
    log(f"Free disk: {shutil.disk_usage(ROOT).free / 2**30:.0f} GB")
    log()

    @step("1. Python packages import")
    def _():
        import fastapi, pymupdf, reportlab, torch, transformers  # noqa: F401, E401

        return f"torch {torch.__version__}, transformers {transformers.__version__}"

    @step("2. Unit tests (no model needed)")
    def _():
        res = subprocess.run([sys.executable, "-m", "pytest", "-q", str(ROOT / "tests")],
                             capture_output=True, text=True, cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(res.stdout[-1500:])
        return res.stdout.strip().splitlines()[-1]

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        @step("3. Translate sample PDF (downloads model on first run, ~300 MB)")
        def _():
            return translate_sample(tmp / "online.de.pdf", offline=False)

        @step("4. Translate again with network access to the model hub blocked")
        def _():
            return translate_sample(tmp / "offline.de.pdf", offline=True)

        @step("5. Keep a copy of the result")
        def _():
            dst = ROOT / "out" / "preflight_sample.de.pdf"
            dst.parent.mkdir(exist_ok=True)
            shutil.copy(tmp / "offline.de.pdf", dst)
            return f"-> {dst}"

    @step("6. OCR available (only needed for scanned PDFs)", required=False)
    def _():
        exe = shutil.which("tesseract")
        if not exe:
            raise RuntimeError("tesseract not installed - scanned PDFs will not work, text PDFs are fine")
        return exe

    log()
    log("RESULT: " + ("READY FOR DEMO" if not failed else f"NOT READY - failed: {', '.join(failed)}"))
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Report written to {REPORT}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
