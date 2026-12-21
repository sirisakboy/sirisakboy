# -*- coding: utf-8 -*-
"""Canonical topic and direction names shared by translation components."""

from __future__ import annotations


class TranslationContextError(ValueError):
    """Raised when a topic or translation direction is invalid."""


_TOPIC_ALIASES = {
    "general_chat": "general",
    "slang": "slang_thai",
    # PCX160 is the one canonical meaning of the old generic ``tech`` label.
    "tech": "tech_pcx160",
}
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
    """Return a safe canonical topic token without touching stored data."""
    if not isinstance(topic, str):
        raise TranslationContextError("invalid_topic")
    value = topic.strip().casefold()
    value = _TOPIC_ALIASES.get(value, value)
    if (
        not value
        or len(value) > 80
        or any(ord(char) < 32 for char in value)
        or "/" in value
        or "\\" in value
    ):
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
    """Return a topic only for pairs with an unambiguous built-in meaning."""
    thai_text = " ".join(str(thai or "").strip().casefold().split())
    english_text = " ".join(str(english or "").strip().casefold().split())
    english_token = english_text.strip(" .,!?:;\"'`()[]{}")

    if thai_text == "555" or "555" in thai_text:
        return "slang_thai"
    if thai_text == "กล่อง":
        if english_token == "box":
            return "general"
        if english_token in {"ecu", "electronic control unit"} or "pcx160" in english_text or "k1zg" in english_text:
            return "tech_pcx160"
    if "ตัดรอบ" in thai_text:
        if english_text.startswith(("cut round", "rev limiter")):
            return "tech_pcx160"
    return None


def infer_topic(thai: str, english: str) -> str:
    """Infer a dictionary topic for a pair, preferring explicit known meanings."""
    pair_topic = expected_topic(thai, english)
    if pair_topic is not None:
        return pair_topic
    combined = f"{thai} {english}".casefold()
    if any(token in combined for token in ("pcx160", "k1zg", "ecu")):
        return "tech_pcx160"
    if any(token in combined for token in ("honda", "pcx", "click")):
        return "tech_honda"
    if any(token in combined for token in ("555", "ขำ", "จัดเลย")):
        return "slang_thai"
    return "general"
