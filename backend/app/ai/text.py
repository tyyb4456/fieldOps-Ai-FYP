"""Keeps what a model reads short."""


def shorten(text: str, length: int) -> str:
    """Line breaks stay. The sign at the end says that something is missing."""
    text = text.strip()
    return text if len(text) <= length else f"{text[: length - 1].rstrip()}…"
