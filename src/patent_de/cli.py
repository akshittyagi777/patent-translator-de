from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

app = typer.Typer(add_completion=False, help="On-prem EN -> DE patent translation (PDF in, PDF out).")


@app.command()
def translate(
    pdf: Path = typer.Argument(..., exists=True, dir_okay=False, help="English patent PDF"),
    output: Optional[Path] = typer.Option(None, "-o", "--output", help="German PDF (default: <name>.de.pdf)"),
    backend: str = typer.Option("marian", help="'marian' (CPU, small) or 'llm' (local OpenAI-compatible server)"),
    model: Optional[str] = typer.Option(None, help="Model name / id for the chosen backend"),
    llm_url: Optional[str] = typer.Option(None, help="Base URL of the local LLM server (llm backend)"),
    allow_remote: bool = typer.Option(False, help="Allow a non-private LLM host. Off by default: data stays local."),
    ocr: bool = typer.Option(False, help="Force OCR even if the PDF has a text layer"),
    review: Optional[Path] = typer.Option(None, help="Write EN/DE segment pairs + warnings as JSON for proofreading"),
):
    """Translate one patent PDF."""
    from .backends import get_backend
    from .pipeline import translate_pdf

    out = output or pdf.with_suffix(".de.pdf")
    be = get_backend(backend, model=model, base_url=llm_url, allow_remote=allow_remote)
    res = translate_pdf(pdf, out, be, force_ocr=ocr, review_json=review)
    typer.echo(f"Wrote {res.out_path}  {res.stats}")
    for w in res.warnings:
        typer.secho(f"  warning: {w}", fg=typer.colors.YELLOW, err=True)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address. Keep 127.0.0.1 unless behind your own network controls."),
    port: int = typer.Option(8080),
):
    """Run the HTTP service (POST /translate)."""
    import uvicorn

    uvicorn.run("patent_de.server:app", host=host, port=port, access_log=False)


if __name__ == "__main__":
    app()
