from __future__ import annotations

import os
import socket
import threading
import webbrowser
from pathlib import Path
from typing import Optional

import typer

app = typer.Typer(add_completion=False, help="On-prem EN -> DE patent translation (PDF in, PDF out).")


@app.command()
def translate(
    pdf: Path = typer.Argument(..., exists=True, dir_okay=False, help="English patent, PDF or DOCX"),
    output: Optional[Path] = typer.Option(None, "-o", "--output", help="Output file, .pdf or .docx (default: <name>.de.pdf)"),
    backend: str = typer.Option("marian", help="'marian' (CPU, small) or 'llm' (local OpenAI-compatible server)"),
    model: Optional[str] = typer.Option(None, help="Model name / id for the chosen backend"),
    llm_url: Optional[str] = typer.Option(None, help="Base URL of the local LLM server (llm backend)"),
    allow_remote: bool = typer.Option(False, help="Allow a non-private LLM host. Off by default: data stays local."),
    ocr: bool = typer.Option(False, help="Force OCR even if the PDF has a text layer"),
    review: Optional[Path] = typer.Option(None, help="Write EN/DE segment pairs + warnings as JSON for proofreading"),
):
    """Translate one patent (PDF or DOCX in, PDF or DOCX out)."""
    from .backends import get_backend
    from .pipeline import translate_pdf

    out = output or pdf.with_suffix(".de.pdf")
    be = get_backend(backend, model=model, base_url=llm_url, allow_remote=allow_remote)
    res = translate_pdf(pdf, out, be, force_ocr=ocr, review_json=review)
    typer.echo(f"Wrote {res.out_path}  {res.stats}")
    for w in res.warnings:
        typer.secho(f"  warning: {w}", fg=typer.colors.YELLOW, err=True)


def _go_offline_if_cached() -> None:
    """If the default model is already on disk, never contact the model hub."""
    if os.environ.get("PATENT_DE_BACKEND", "marian") != "marian" or "HF_HUB_OFFLINE" in os.environ:
        return
    model = os.environ.get("PATENT_DE_MARIAN_MODEL", "Helsinki-NLP/opus-mt-en-de")
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    snapshots = hf_home / "hub" / ("models--" + model.replace("/", "--")) / "snapshots"
    if snapshots.is_dir() and any(snapshots.iterdir()):
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"


def _free_port(host: str, preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket() as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise typer.BadParameter(f"No free port near {preferred}")


@app.command()
def ui(
    port: int = typer.Option(8080, help="Preferred port; the next free one is used if it is taken"),
    no_browser: bool = typer.Option(False, help="Do not open the browser automatically"),
):
    """Open the translator in your browser (runs locally; stop with Ctrl+C)."""
    import uvicorn

    _go_offline_if_cached()
    host = "127.0.0.1"
    port = _free_port(host, port)
    url = f"http://{host}:{port}"
    typer.echo(f"Patent Translator is running at {url}")
    typer.echo("Leave this window open while you use it. Press Ctrl+C here to stop.")
    if not no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("patent_de.server:app", host=host, port=port, access_log=False, log_level="warning")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address. Keep 127.0.0.1 unless behind your own network controls."),
    port: int = typer.Option(8080),
):
    """Run the HTTP service without opening a browser (UI at /, API at /translate)."""
    import uvicorn

    uvicorn.run("patent_de.server:app", host=host, port=port, access_log=False)


if __name__ == "__main__":
    app()
