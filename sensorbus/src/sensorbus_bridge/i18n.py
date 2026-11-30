"""Choosing a language version of contract texts."""

from __future__ import annotations

from collections.abc import Mapping

from .contract.model import LocalizedText

FALLBACK_LANGUAGE = "en"


def language_candidates(language: str | None) -> list[str]:
    """E.g. "pt-BR" -> ["pt-BR", "pt_BR", "pt", "en"]."""
    candidates: list[str] = []
    if language:
        candidates.append(language)
        candidates.append(language.replace("-", "_"))
        candidates.append(language.replace("_", "-"))
        base = language.replace("_", "-").split("-")[0]
        candidates.append(base)
    candidates.append(FALLBACK_LANGUAGE)
    seen: set[str] = set()
    return [c for c in candidates if not (c in seen or seen.add(c))]


def localize(text: LocalizedText, language: str | None) -> str:
    if isinstance(text, str):
        return text
    if isinstance(text, Mapping):
        lowered = {k.lower(): v for k, v in text.items()}
        for candidate in language_candidates(language):
            if candidate in text:
                return text[candidate]
            if candidate.lower() in lowered:
                return lowered[candidate.lower()]
        # Validation guarantees "en"; be defensive anyway.
        return next(iter(text.values()))
    raise TypeError(f"unsupported text type: {type(text).__name__}")
