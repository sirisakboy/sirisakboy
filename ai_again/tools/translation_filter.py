# -*- coding: utf-8 -*-
"""Deterministic quality gates for topic- and direction-aware translations."""

from __future__ import annotations

import unicodedata

from tools.translation_context import (
    TranslationContextError,
    infer_topic,
    normalize_dir,
    normalize_topic,
)

PASS_SCORE = 80


def _filter_th_to_en(th_text: str, en_text: str) -> tuple[bool, str, str]:
    """Validate one canonical Thai/English pair and apply generic safe fixes."""
    if not isinstance(th_text, str) or not isinstance(en_text, str):
        return False, "invalid_input", ""

    source = th_text.strip()
    translated = en_text.strip()
    if not source:
        return False, "empty_source", translated
    if not translated:
        return False, "empty_translation", translated
    normalized_translation = " ".join(translated.casefold().split()).strip(" .!?;:")
    if normalized_translation in {
        "unknown",
        "untranslated",
        "n/a",
        "na",
        "not available",
        "unable to translate",
        "failed to translate",
        "translation unavailable",
        "แปลไม่ออก",
        "แปลไม่ได้",
        "ไม่สามารถแปลได้",
    }:
        return False, "untranslated", translated

    return True, "pass", translated


def _has_thai_letter(text: str) -> bool:
    return any(
        0x0E00 <= ord(char) <= 0x0E7F and unicodedata.category(char).startswith("L")
        for char in text
    )


def _validate_topic(thai: str, english: str, topic: object) -> tuple[bool, str]:
    """Normalize a caller-defined topic without term-specific restrictions."""
    try:
        normalized = infer_topic(thai, english) if topic is None else normalize_topic(topic)
    except TranslationContextError:
        return False, "invalid_topic"
    return True, normalized


def filter_translation(
    th_text: str,
    en_text_from_aws: str,
    topic: str | None = None,
    dir: str = "th2en",
    *,
    direction: str | None = None,
) -> tuple[bool, str, str]:
    """Return ``(pass, reason, fixed_target)`` for a canonical Thai/English pair.

    ``topic`` is an unrestricted user-defined label; the term itself does not
    force a topic or require prior registration. ``dir`` is checked on every
    call so Thai→English and English→Thai rows can never bleed into one
    another. ``direction`` is a compatibility spelling for callers that prefer
    a descriptive keyword.
    """
    if direction is not None:
        if dir != "th2en":
            try:
                if normalize_dir(dir) != normalize_dir(direction):
                    return False, "invalid_direction", ""
            except TranslationContextError:
                return False, "invalid_direction", ""
        dir = direction
    try:
        direction_key = normalize_dir(dir)
    except TranslationContextError:
        return False, "invalid_direction", ""

    if not isinstance(th_text, str) or not isinstance(en_text_from_aws, str):
        return False, "invalid_input", ""
    if direction_key == "en2th":
        # In canonical storage the fields remain (Thai, English), regardless of
        # which language was the provider's source. Validate the English source
        # and Thai result without changing the stored field order.
        passed, reason, fixed_english = _filter_th_to_en(th_text, en_text_from_aws)
        if not passed:
            return False, reason, th_text.strip()
        if not _has_thai_letter(th_text):
            return False, "invalid_target_language", th_text.strip()
        valid_topic, _topic_key = _validate_topic(th_text, fixed_english, topic)
        if not valid_topic:
            return False, _topic_key, th_text.strip()
        return True, reason, th_text.strip()

    passed, reason, fixed_english = _filter_th_to_en(th_text, en_text_from_aws)
    if not passed:
        return False, reason, fixed_english
    valid_topic, topic_result = _validate_topic(th_text, fixed_english, topic)
    if not valid_topic:
        return False, topic_result, fixed_english
    return True, reason, fixed_english


def filter_english_to_th(
    english_text: str,
    thai_text: str,
    *,
    topic: str | None = None,
    dir: str = "en2th",
) -> tuple[bool, str, str]:
    """Validate an English→Thai result and return its canonical English pair."""
    try:
        direction_key = normalize_dir(dir)
    except TranslationContextError:
        return False, "invalid_direction", ""
    if direction_key != "en2th":
        return False, "invalid_direction", ""
    if not isinstance(english_text, str) or not isinstance(thai_text, str):
        return False, "invalid_input", ""

    english = english_text.strip()
    thai = thai_text.strip()
    passed, reason, fixed_english = _filter_th_to_en(thai, english)
    if not passed:
        return False, reason, fixed_english
    if not _has_thai_letter(thai):
        return False, "invalid_target_language", fixed_english
    valid_topic, topic_result = _validate_topic(thai, fixed_english, topic)
    if not valid_topic:
        return False, topic_result, fixed_english
    return True, reason, fixed_english
