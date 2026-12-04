"""Local LLM backend. Talks to an OpenAI-compatible server that YOU host
(Ollama, llama.cpp server, vLLM). Refuses non-private hosts by default so
patent text cannot leave the machine / VPC by misconfiguration.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

DEFAULT_BASE_URL = os.environ.get("PATENT_DE_LLM_URL", "http://127.0.0.1:11434/v1")
DEFAULT_MODEL = os.environ.get("PATENT_DE_LLM_MODEL", "gemma3:12b")
DEFAULT_GLOSSARY = Path(__file__).resolve().parent.parent / "glossary.yaml"

SYSTEM_PROMPT = """Du bist ein erfahrener Patentübersetzer (Englisch → Deutsch). \
Übersetze den englischen Patenttext in die Sprache einer deutschen Patentschrift.

Regeln:
- Übersetze vollständig und inhaltsgetreu. Nichts hinzufügen, nichts weglassen, nichts erläutern.
- Verwende die übliche deutsche Patentsprache und halte Fachbegriffe im gesamten Dokument konsistent.
- Bezugszeichen, Zahlen, Einheiten, Formeln und Figurenverweise unverändert übernehmen ("FIG. 1" → "Fig. 1").
- Ein Anspruch bleibt ein einziger Satz. Rückbezüge wie "of claim 1" → "nach Anspruch 1".
- Gib ausschließlich die deutsche Übersetzung aus, ohne Anführungszeichen und ohne Kommentar.
{glossary}"""

KIND_HINT = {
    "title": "Dies ist die Bezeichnung der Erfindung.",
    "heading": "Dies ist eine Abschnittsüberschrift.",
    "description": "Dies ist ein Absatz der Beschreibung.",
    "claim": "Dies ist ein Patentanspruch (ohne Nummer).",
    "abstract": "Dies ist die Zusammenfassung.",
}


def assert_private(base_url: str) -> None:
    """Raise unless every address the host resolves to is loopback or private."""
    host = urlparse(base_url).hostname
    if not host:
        raise ValueError(f"Invalid LLM URL: {base_url!r}")
    try:
        addrs = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except socket.gaierror as e:
        raise ValueError(f"Cannot resolve LLM host {host!r}: {e}") from e
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not (ip.is_loopback or ip.is_private or ip.is_link_local):
            raise PermissionError(
                f"LLM host {host!r} resolves to public address {a}. Refusing to send patent text "
                "off-premises. Pass allow_remote only if this endpoint is one you control."
            )


def _glossary_text(path: Path | None) -> str:
    if not path or not Path(path).exists():
        return ""
    terms = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("terms", {})
    if not terms:
        return ""
    lines = "\n".join(f'- "{en}" → "{de}"' for en, de in terms.items())
    return f"\nVerbindliche Terminologie:\n{lines}"


class LocalLLMBackend:
    name = "llm"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        allow_remote: bool = False,
        glossary: str | Path | None = DEFAULT_GLOSSARY,
        timeout: float = 600.0,
    ):
        if not allow_remote:
            assert_private(base_url)
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.system = SYSTEM_PROMPT.format(glossary=_glossary_text(Path(glossary) if glossary else None))
        # trust_env=False: ignore HTTP(S)_PROXY so requests cannot be routed through a proxy.
        self.client = httpx.Client(timeout=timeout, trust_env=False)

    def _one(self, text: str, kind: str) -> str:
        r = self.client.post(
            f"{self.base_url}/chat/completions",
            json={
                "model": self.model_name,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": self.system},
                    {"role": "user", "content": f"{KIND_HINT.get(kind, '')}\n\n{text}"},
                ],
            },
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()

    def translate(self, texts: list[str], kind: str = "description") -> list[str]:
        return [self._one(t, kind) for t in texts]
