# -*- coding: utf-8 -*-
"""Canonical topic and direction names shared by translation components.

Topics are user-defined labels rather than members of a fixed catalogue. The
normalizer only trims/canonicalizes safe text; storage code is responsible for
mapping labels to safe filenames.
"""

from __future__ import annotations

import unicodedata


class TranslationContextError(ValueError):
    """Raised when a topic or translation direction is invalid."""


MAX_TOPIC_CHARS = 1024
_DIRECTIONS = {
    "th2en": "th2en",
    "th_to_en": "th2en",
    "th-to-en": "th2en",
    "th→en": "th2en",
    "en2th": "en2th",
    "en_to_th": "en2th",
    "en-to-th": "en2th",
    "en→th": "en2th",
}


def normalize_topic(topic: object) -> str:
    """Return a canonical user-defined topic label without an allowlist.

    Topic text is stored as data and never interpolated into a path. Slashes,
    punctuation, spaces, and non-ASCII names are therefore valid. Control
    characters and unreasonably long labels remain rejected as safety limits.
    """
    if not isinstance(topic, str):
        raise TranslationContextError("invalid_topic")
    if any(unicodedata.category(char) in {"Cc", "Cs"} for char in topic):
        raise TranslationContextError("invalid_topic")
    value = unicodedata.normalize("NFC", " ".join(topic.split()).strip()).casefold()
    if not value or len(value) > MAX_TOPIC_CHARS:
        raise TranslationContextError("invalid_topic")
    return value


def normalize_dir(direction: object) -> str:
    """Normalize direction labels to isolated ``th2en``/``en2th`` sets."""
    if not isinstance(direction, str):
        raise TranslationContextError("invalid_direction")
    value = direction.strip().casefold()
    try:
        return _DIRECTIONS[value]
    except KeyError:
        raise TranslationContextError("invalid_direction") from None


def expected_topic(thai: str, english: str) -> str | None:
    """Return no forced topic: term meanings do not dictate user topic labels."""
    del thai, english
    return None


def infer_topic(thai: str, english: str) -> str:
    """Use the neutral default when a caller does not provide a topic."""
    del thai, english
    return "general"
