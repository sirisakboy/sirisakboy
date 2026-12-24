# -*- coding: utf-8 -*-
"""Explicit Gemini T2T → AI Horde workflow, isolated from normal chat.

Gemini only prepares/reviews prompts. AI Horde is the sole user-facing answer
provider. Both providers receive the same compact, allowlisted local context
bundle for the current request; this module never reads Dropbox MCP data.
"""

from __future__ import annotations

import json
import os
import unicodedata
from typing import Callable

import gemini_t2t
import learner
import public_ai
from tools import t2t_store

MAX_CONTEXT_CHARS = 4_000
MAX_HORDE_INPUT_CHARS = 12_000
MAX_CONTEXT_RECORDS = 3
MAX_REQUEST_CHARS = 1_100
_ALLOWED_CONTEXT_SOURCES = {"manual", "file"}


class T2TWorkflowError(RuntimeError):
    """Safe workflow error; never contains prompts, context, or API credentials."""

    _CODES = {
        "invalid_request", "request_too_large", "prompt_too_large", "context_too_large", "no_result",
        "store_failed", "no_previous_turn", "invalid_feedback",
    }

    def __init__(self, code: str):
        self.code = code if code in self._CODES else "invalid_request"
        super().__init__(self.code)


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    visible: list[str] = []
    for char in value:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs"} and char not in {"\n", "\t"}:
            continue
        if category == "Cf" and char not in {"\u200c", "\u200d"}:
            continue
        visible.append(char)
    return "".join(visible).strip()[:limit]


def _context_json_size(context: dict) -> int:
    return len(json.dumps(context, ensure_ascii=False, separators=(",", ":")))


def build_shared_context(db: object, request: str) -> dict:
    """Select only matching, owner-supplied/file-ingested knowledge and skills.

    User profile, contact fields, raw chat history, auto-learned web snippets,
    and unapproved/low-confidence entries are deliberately excluded. The exact
    returned object is passed to Gemini and AI Horde.
    """
    bundle: dict = {"knowledge": [], "skills": []}
    if not isinstance(db, dict) or not request.strip():
        return bundle

    candidates: list[tuple[str, dict]] = []
    try:
        for item in learner.search_knowledge(db, request, limit=50):
            if (
                isinstance(item, dict)
                and item.get("source") in _ALLOWED_CONTEXT_SOURCES
                and int(item.get("confidence", 0) or 0) >= 80
            ):
                candidates.append(("knowledge", item))
        for item in learner.search_skills(db, request, limit=50):
            if (
                isinstance(item, dict)
                and item.get("source") in _ALLOWED_CONTEXT_SOURCES
                and int(item.get("confidence", 0) or 0) >= 80
            ):
                candidates.append(("skills", item))
    except (KeyError, TypeError, ValueError):
        return bundle

    for kind, item in candidates:
        if len(bundle[kind]) >= MAX_CONTEXT_RECORDS:
            continue
        if kind == "knowledge":
            record = {
                "id": _clean_text(item.get("id", ""), 48),
                "topic": _clean_text(item.get("topic", ""), 180),
                "question": _clean_text(item.get("question", ""), 360),
                "answer": _clean_text(item.get("answer", ""), 700),
                "tags": [
                    _clean_text(tag, 80)
                    for tag in item.get("tags", [])[:6]
                    if isinstance(tag, str) and _clean_text(tag, 80)
                ] if isinstance(item.get("tags"), list) else [],
                "source": item.get("source"),
            }
            if not record["topic"] or not record["answer"]:
                continue
        else:
            steps = item.get("steps", [])
            record = {
                "id": _clean_text(item.get("id", ""), 48),
                "skill_name": _clean_text(item.get("skill_name", ""), 180),
                "steps": [
                    _clean_text(step, 220)
                    for step in steps[:10]
                    if isinstance(step, str) and _clean_text(step, 220)
                ] if isinstance(steps, list) else [],
                "source": item.get("source"),
            }
            if not record["skill_name"] or not record["steps"]:
                continue
        trial = {key: list(rows) for key, rows in bundle.items()}
        trial[kind].append(record)
        if _context_json_size(trial) <= MAX_CONTEXT_CHARS:
            bundle = trial
    return bundle


def simulate_prompt(prompt: object, shared_context: object) -> dict:
    """Local preflight only: validate size/shape; never predicts Horde's answer."""
    text = _clean_text(prompt, gemini_t2t.MAX_PROMPT_CHARS + 1)
    if not text:
        raise T2TWorkflowError("no_result")
    if len(text) > gemini_t2t.MAX_PROMPT_CHARS:
        raise T2TWorkflowError("prompt_too_large")
    if not isinstance(shared_context, dict):
        raise T2TWorkflowError("invalid_request")
    try:
        payload = json.dumps(
            {"optimized_task": text, "shared_context": shared_context},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError, RecursionError):
        raise T2TWorkflowError("invalid_request") from None
    if len(payload) > MAX_HORDE_INPUT_CHARS:
        raise T2TWorkflowError("context_too_large")
    return {
        "preflight_status": "passed",
        "prompt_chars": len(text),
        "payload_chars": len(payload),
        "context_records": sum(len(rows) for rows in shared_context.values() if isinstance(rows, list)),
    }


def _previous_turn_for_review(path: str | os.PathLike[str] | None) -> dict | None:
    previous = t2t_store.latest(path)
    if not previous:
        return None
    # Historical context is not re-attached here. Gemini sees the exact current
    # allowlisted bundle that is sent to Horde; the previous prompt/answer and
    # optional owner-reported outcome are review-only, separate metadata.
    return {
        "prompt_version": previous.get("prompt_version"),
        "user_request": previous.get("user_request", ""),
        "horde_prompt": previous.get("horde_prompt", ""),
        "horde_answer": previous.get("horde_answer", ""),
        "outcome_feedback": previous.get("outcome_feedback", ""),
        "gemini_review": previous.get("gemini_review", ""),
    }


def simulate_locally(request: object, db: object) -> dict:
    """Offline-only shape/size preflight using the original text, no model calls."""
    text = _clean_text(request, MAX_REQUEST_CHARS + 1)
    if not text:
        return {"status": "invalid_request"}
    if len(text) > MAX_REQUEST_CHARS:
        return {"status": "request_too_large"}
    try:
        context = build_shared_context(db, text)
        preflight = simulate_prompt(text, context)
    except T2TWorkflowError as exc:
        return {"status": exc.code}
    return {
        "status": "local_simulated",
        **preflight,
        "horde_called": False,
        "gemini_called": False,
    }


def replay_latest(*, store_path: str | os.PathLike[str] | None = None) -> dict:
    """Replay local T2T ledger validation only; never resends a prompt to a provider."""
    try:
        previous = t2t_store.latest(store_path)
        if not previous:
            return {"status": "no_previous_turn"}
        preflight = simulate_prompt(previous.get("horde_prompt", ""), previous.get("shared_context", {}))
    except t2t_store.T2TStoreError:
        return {"status": "store_failed"}
    except T2TWorkflowError as exc:
        return {"status": exc.code}
    return {
        "status": "replayed",
        "prompt_version": previous.get("prompt_version"),
        "answer_chars": len(previous.get("horde_answer", "")),
        "feedback_recorded": bool(previous.get("outcome_feedback")),
        **preflight,
        "gemini_called": False,
        "horde_called": False,
    }


def run_t2t(
    request: object,
    db: object,
    *,
    allow_network: bool,
    allow_horde: bool = True,
    simulate_only: bool = False,
    store_path: str | os.PathLike[str] | None = None,
    prompt_builder: Callable[..., dict] | None = None,
    horde_asker: Callable[..., dict] | None = None,
) -> dict:
    """Prepare one T2T prompt and optionally send it to AI Horde exactly once."""
    text = _clean_text(request, MAX_REQUEST_CHARS + 1)
    if not text:
        return {"status": "invalid_request"}
    if len(text) > MAX_REQUEST_CHARS:
        return {"status": "request_too_large"}
    if not allow_network:
        return {"status": "offline"}
    if not simulate_only and (not allow_horde or not public_ai.is_enabled()):
        return {"status": "horde_disabled"}
    if not os.environ.get(gemini_t2t.API_KEY_ENV, "").strip():
        return {"status": "missing_key"}

    try:
        context = build_shared_context(db, text)
        previous_turn = _previous_turn_for_review(store_path)
        create_prompt = prompt_builder or gemini_t2t.build_horde_prompt
        generated = create_prompt(
            text,
            context,
            previous_turn,
            allow_network=True,
        )
        if not isinstance(generated, dict) or generated.get("status") != "found":
            return {"status": "gemini_unavailable"}
        prompt = _clean_text(generated.get("horde_prompt"), gemini_t2t.MAX_PROMPT_CHARS + 1)
        if len(prompt) > gemini_t2t.MAX_PROMPT_CHARS:
            raise T2TWorkflowError("prompt_too_large")
        preflight = simulate_prompt(prompt, context)
    except gemini_t2t.GeminiT2TError as exc:
        return {"status": f"gemini_{exc.code}"}
    except t2t_store.T2TStoreError as exc:
        return {"status": f"store_{exc.args[0] if exc.args else 'failed'}"}
    except T2TWorkflowError as exc:
        return {"status": exc.code}
    except Exception:
        return {"status": "gemini_unavailable"}

    if simulate_only:
        return {
            "status": "simulated",
            "gemini_model": _clean_text(generated.get("model", ""), 160),
            **preflight,
            "horde_called": False,
        }

    ask_horde = horde_asker or public_ai.ask_t2t
    try:
        horde_result = ask_horde(
            prompt,
            context,
            allow_network=allow_network,
        )
    except Exception:
        return {"status": "horde_unavailable", "horde_called": True}
    if not isinstance(horde_result, dict) or horde_result.get("status") != "found":
        return {
            "status": str(horde_result.get("status", "horde_unavailable"))
            if isinstance(horde_result, dict) else "horde_unavailable",
            "horde_called": True,
        }

    try:
        record = t2t_store.append_turn({
            "prompt_version": t2t_store.next_prompt_version(store_path),
            "user_request": text,
            "shared_context": context,
            "horde_prompt": prompt,
            "gemini_review": generated.get("review_note", ""),
            "gemini_model": generated.get("model", ""),
            "gemini_usage": generated.get("usage", {}),
            "horde_answer": horde_result.get("answer", ""),
            "horde_model": horde_result.get("model", ""),
        }, store_path)
        store_status = "saved"
    except t2t_store.T2TStoreError:
        # The current AI Horde answer must still be relayed if local history
        # storage fails; never fall back to a Gemini answer.
        record = None
        store_status = "failed"

    return {
        "status": "found",
        "answer": horde_result.get("answer", ""),
        "horde_model": horde_result.get("model", ""),
        "gemini_model": _clean_text(generated.get("model", ""), 160),
        "gemini_review": _clean_text(generated.get("review_note", ""), 500),
        "gemini_usage": generated.get("usage", {}),
        "prompt_version": record.get("prompt_version") if record else None,
        "store_status": store_status,
        **preflight,
    }


def record_outcome_feedback(
    feedback: object,
    *,
    store_path: str | os.PathLike[str] | None = None,
) -> dict:
    """Store user-reported outcome for Gemini to review with the next T2T turn."""
    text = _clean_text(feedback, t2t_store.MAX_FEEDBACK_CHARS)
    if not text:
        return {"status": "invalid_feedback"}
    try:
        record = t2t_store.add_outcome_feedback(text, store_path)
    except t2t_store.T2TStoreError:
        return {"status": "store_failed"}
    if record is None:
        return {"status": "no_previous_turn"}
    return {"status": "saved", "prompt_version": record.get("prompt_version")}
