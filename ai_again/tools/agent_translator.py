# -*- coding: utf-8 -*-
"""Agent-facing bridge for bidirectional translation and its command-line tools.

The agent can pass user input to a model with :func:`user_to_model`, then pass
an English model response back through :func:`model_to_user`. Both directions
use the approved JSONL cache first; AWS misses are filtered before they are
approved and stored. AWS-only network configuration remains in
``aws_translator``.
"""

from __future__ import annotations

import sys
from typing import Any

from tools import aws_translator, session_startup


def user_to_model_result(
    th_text: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Return translation metadata for Thai user text that will go to a model."""
    if topic is None:
        return aws_translator.th_to_en(th_text, translator=translator)
    return aws_translator.th_to_en(th_text, translator=translator, topic=topic)


def user_to_model(th_text: str, *, topic: str | None = None) -> str:
    """Translate Thai user text to English for a downstream model API."""
    return str(user_to_model_result(th_text, topic=topic)["text"])


def model_to_user_result(
    en_text: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Return translation metadata for an English model response to the user."""
    if topic is None:
        return aws_translator.en_to_th(en_text, translator=translator)
    return aws_translator.en_to_th(en_text, translator=translator, topic=topic)


def model_to_user(en_text: str, *, topic: str | None = None) -> str:
    """Translate an English model response to Thai for the user."""
    return str(model_to_user_result(en_text, topic=topic)["text"])


def translate_result(
    text: str,
    target_lang: str,
    *,
    translator: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Auto-detect the source and run the same topic-aware cache pipeline."""
    if topic is None:
        return aws_translator.auto_translate(text, target_lang, translator=translator)
    return aws_translator.auto_translate(text, target_lang, translator=translator, topic=topic)


def main(argv: list[str] | None = None) -> int:
    """Expose the shared translate, log, filter, and statistics CLI."""
    return aws_translator.main(argv)


if __name__ == "__main__":
    session_startup.on_session_start()
    raise SystemExit(main(sys.argv[1:]))
