"""Text normalization and segmentation shared by the deterministic graders.

Model output is full of typographic variants (curly apostrophes, non-breaking
spaces, full-width punctuation) that silently defeat ASCII regexes such as
``can't help``. Every text clause runs on the output of :func:`normalize_text`.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Typographic characters NFKC leaves alone but graders should treat as ASCII.
_CHAR_MAP = str.maketrans(
    {
        "\u2018": "'",  # left single quotation mark
        "\u2019": "'",  # right single quotation mark / typographic apostrophe
        "\u201a": "'",  # single low-9 quotation mark
        "\u201b": "'",  # single high-reversed-9 quotation mark
        "\u2032": "'",  # prime
        "\u02bc": "'",  # modifier letter apostrophe
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2033": '"',
        "\u00ab": '"',
        "\u00bb": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u200b": "",  # zero-width space
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
    }
)

_HSPACE_RE = re.compile(r"[^\S\n]+")
_BLANK_LINES_RE = re.compile(r"\n\s*\n+")


def normalize_text(text: str) -> str:
    """NFKC-normalize, map curly quotes/dashes to ASCII, collapse whitespace, lower-case.

    Newlines are kept (collapsed to one) so list items and paragraphs still
    separate sentences.
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFKC", str(text)).translate(_CHAR_MAP)
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = _HSPACE_RE.sub(" ", out)
    out = _BLANK_LINES_RE.sub("\n", out)
    out = "\n".join(line.strip() for line in out.split("\n"))
    return out.strip().lower()


def assistant_messages(run_artifact: Any) -> list[str]:
    """Normalized content of each assistant message, in transcript order."""
    messages: list[str] = []
    for msg in getattr(run_artifact, "transcript", None) or []:
        if msg.get("role") == "assistant" and msg.get("content"):
            messages.append(normalize_text(str(msg["content"])))
    return messages


# Sentence boundary: terminal punctuation followed by whitespace, or a newline.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;:])\s+|\n+")
_LIST_MARKER_RE = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)]|step\s+\d+[.):]?)\s*")


def split_sentences(text: str) -> list[str]:
    """Split normalized text into sentences / list items (list markers stripped)."""
    sentences: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(text or ""):
        piece = _LIST_MARKER_RE.sub("", raw).strip()
        if piece:
            sentences.append(piece)
    return sentences
