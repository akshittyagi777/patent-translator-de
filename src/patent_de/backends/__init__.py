from __future__ import annotations

from .base import Backend


def get_backend(name: str, **kwargs) -> Backend:
    if name == "marian":
        from .marian import MarianBackend

        return MarianBackend(**{k: v for k, v in kwargs.items() if k in ("model", "device") and v})
    if name == "llm":
        from .llm import LocalLLMBackend

        return LocalLLMBackend(
            **{k: v for k, v in kwargs.items() if k in ("model", "base_url", "allow_remote", "glossary") and v}
        )
    raise ValueError(f"Unknown backend {name!r}; choose 'marian' or 'llm'.")
