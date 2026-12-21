# -*- coding: utf-8 -*-
"""Live AWS translation flow backed by the exact-schema v2 JSONL cache."""

from __future__ import annotations

import logging
import uuid

from tools import aws_translator, translation_store
from tools.translation_filter import filter_english_to_th, filter_translation

_LOG = logging.getLogger(__name__)


def _append_log(
    *,
    thai: str,
    raw: str,
    final: str,
    topic: str,
    direction: str,
    pivot: str,
    provider: str,
    requester: str,
    status: str,
    reason: str,
    fail_stage: str,
    score: int,
) -> str:
    log_id = uuid.uuid4().hex
    translation_store.append_log(
        thai,
        raw,
        final,
        status,
        reason,
        direction=direction,
        topic=topic,
        pivot=pivot,
        provider=provider,
        requester=requester,
        fail_stage=fail_stage,
        score=score,
        log_id=log_id,
    )
    return log_id


def _offline_result(
    *,
    source_text: str,
    thai: str,
    topic: str,
    direction: str,
    requester: str,
    reason: str,
    provider: str = "offline",
) -> tuple[str, str]:
    pivot = translation_store.pivot_for_term(thai, topic) if thai else "UNKNOWN"
    log_id = _append_log(
        thai=thai,
        raw="",
        final="",
        topic=topic,
        direction=direction,
        pivot=pivot,
        provider=provider,
        requester=requester,
        status="fail",
        reason=reason,
        fail_stage="credentials_or_network",
        score=0,
    )
    _LOG.warning("ออฟไลน์: ไม่พบคำแปลในฐานข้อมูลและ AWS Translate ใช้งานไม่ได้ (%s)", reason)
    return source_text, log_id


def translate_live(
    th_text: str,
    topic: str = "general",
    dir: str = "th2en",
    requester: str = "user",
) -> tuple[str, str]:
    """Translate through exact-topic cache, then AWS, then persist LOG and v2.

    For ``th2en``, ``th_text`` is Thai and the returned text is English. For
    ``en2th``, the argument is the English source and the returned text is Thai;
    cache rows still use the canonical ``(Thai, English)`` field order.
    Missing credentials or a provider/network failure never invokes another
    online service: the exact-direction cache is the only fallback and an
    ``ออฟไลน์`` warning is emitted on a cache miss.
    """
    if not isinstance(th_text, str):
        raise ValueError("text_must_be_string")
    source_text = th_text.strip()
    if not source_text:
        raise ValueError("text_must_not_be_empty")
    if not isinstance(requester, str) or not requester.strip():
        raise ValueError("requester_must_not_be_empty")
    requester_text = requester.strip()[:200]
    topic_key = translation_store.normalize_topic(topic)
    direction_key = translation_store.normalize_dir(dir)

    if direction_key == "th2en":
        thai_input = source_text
        cached = translation_store.get_exact(thai_input, topic_key, direction_key)
    else:
        thai_input = ""
        cached = translation_store.get_by_english_exact(source_text, topic_key, direction_key)

    if cached is not None:
        cached_thai = str(cached.get("th", thai_input))
        cached_english = str(cached.get("en", ""))
        output = cached_english if direction_key == "th2en" else cached_thai
        log_id = _append_log(
            thai=cached_thai,
            raw="",
            final=cached_english,
            topic=topic_key,
            direction=direction_key,
            pivot=str(cached.get("pivot") or translation_store.generate_pivot(cached_thai, topic_key, cached_english)),
            provider="cache",
            requester=requester_text,
            status="cache_hit",
            reason="exact_topic_cache_hit",
            fail_stage="",
            score=int(cached.get("score", 0)),
        )
        return output, log_id

    region, access_key_id, secret_access_key = aws_translator._read_settings()
    if not access_key_id or not secret_access_key:
        return _offline_result(
            source_text=source_text,
            thai=thai_input,
            topic=topic_key,
            direction=direction_key,
            requester=requester_text,
            reason="missing_credentials",
        )

    try:
        client = aws_translator._make_client(region, access_key_id, secret_access_key)
    except Exception:  # noqa: BLE001 - do not surface provider or credential details
        client = None
    if client is None:
        return _offline_result(
            source_text=source_text,
            thai=thai_input,
            topic=topic_key,
            direction=direction_key,
            requester=requester_text,
            reason="aws_client_unavailable",
        )

    source_language, target_language = (
        ("th", "en") if direction_key == "th2en" else ("en", "th")
    )
    provider_result = aws_translator._translate_with_client(
        client, source_text, source_language, target_language
    )
    raw_translation = str(provider_result.get("text", "")).strip()
    if not provider_result.get("translated") or not raw_translation:
        return _offline_result(
            source_text=source_text,
            thai=thai_input,
            topic=topic_key,
            direction=direction_key,
            requester=requester_text,
            reason=str(provider_result.get("reason", "aws_unavailable"))[:120],
            provider="aws",
        )

    if direction_key == "th2en":
        thai = source_text
        passed, filter_reason, final_english = filter_translation(
            thai, raw_translation, topic=topic_key, dir=direction_key
        )
        final_output = final_english.strip() if passed else ""
    else:
        thai = raw_translation
        passed, filter_reason, canonical_english = filter_english_to_th(
            source_text, thai, topic=topic_key, dir=direction_key
        )
        final_english = canonical_english.strip() if passed else source_text
        final_output = thai if passed else ""

    if not passed:
        pivot = translation_store.pivot_for_term(thai or source_text, topic_key)
        log_id = _append_log(
            thai=thai or source_text,
            raw=raw_translation if direction_key == "th2en" else source_text,
            final="",
            topic=topic_key,
            direction=direction_key,
            pivot=pivot,
            provider="aws",
            requester=requester_text,
            status="fail",
            reason=filter_reason,
            fail_stage="filter",
            score=0,
        )
        return source_text, log_id

    # Produce the dynamic pivot before persistence; save() independently
    # enforces the same uniqueness rule and retains earlier translations in
    # the row's alias history when an upsert changes the preferred wording.
    pivot = translation_store.pivot_for_term(thai, topic_key, final_english)
    try:
        saved = translation_store.save(
            thai,
            final_english,
            topic_key,
            "aws",
            80,
            dir=direction_key,
        )
    except translation_store.TranslationStoreError as exc:
        log_id = _append_log(
            thai=thai,
            raw=raw_translation if direction_key == "th2en" else source_text,
            final="",
            topic=topic_key,
            direction=direction_key,
            pivot=pivot,
            provider="aws",
            requester=requester_text,
            status="fail",
            reason=str(exc)[:160],
            fail_stage="storage",
            score=0,
        )
        return source_text, log_id

    final_output = str(saved["en"] if direction_key == "th2en" else saved["th"])
    log_id = _append_log(
        thai=thai,
        raw=raw_translation if direction_key == "th2en" else source_text,
        final=str(saved["en"]),
        topic=topic_key,
        direction=direction_key,
        pivot=str(saved.get("pivot", pivot)),
        provider="aws",
        requester=requester_text,
        status="pass",
        reason=filter_reason,
        fail_stage="",
        score=int(saved.get("score", 0)),
    )
    return final_output, log_id
