from __future__ import annotations

from typing import Protocol


class Backend(Protocol):
    name: str

    def translate(self, texts: list[str], kind: str = "description") -> list[str]:
        """Translate English paragraphs to German.

        kind is one of "title", "heading", "description", "claim", "abstract".
        Must return exactly one output per input, in order.
        """
        ...
