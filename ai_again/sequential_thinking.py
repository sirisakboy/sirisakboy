# -*- coding: utf-8 -*-
"""Local Sequential Thinking session engine and MCP stdio server.

The engine is deliberately stdlib-only, network-free, and memory-only. Each
server process owns one ephemeral sequence; it does not write thoughts to disk.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from typing import Any, TextIO

DEFAULT_TOTAL_THOUGHTS = 4
MAX_TOTAL_THOUGHTS = 1000
MAX_THOUGHT_CHARS = 12_000
MAX_TOPIC_CHARS = 1000
THOUGHT_TYPES = ("thought", "hypothesis", "verification", "final")

_ALLOWED_INPUT_FIELDS = {
    "thought",
    "thoughtNumber",
    "totalThoughts",
    "nextThoughtNeeded",
    "isRevision",
    "revisesThought",
    "branchFromThought",
    "branchId",
    "needsMoreThoughts",
    "thoughtType",
    "verifiesThought",
}
_BRANCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ThinkingInputError(ValueError):
    """A local thinking request is invalid or cannot be accepted yet."""


def _positive_int(value: object, name: str, maximum: int = MAX_TOTAL_THOUGHTS) -> int:
    # bool is a subclass of int in Python, but is not a valid thought number.
    if type(value) is not int or value < 1 or value > maximum:
        raise ThinkingInputError(f"{name} ต้องเป็นจำนวนเต็มตั้งแต่ 1 ถึง {maximum}")
    return value


def _clean_text(value: object, name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ThinkingInputError(f"{name} ต้องเป็นข้อความ")
    # Keep line breaks/tabs, but discard terminal controls and invisible
    # formatting controls that can spoof a CLI status display.
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    visible: list[str] = []
    for char in normalized:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs"} and char not in {"\n", "\t"}:
            continue
        if category == "Cf" and char not in {"\u200c", "\u200d"}:
            continue
        visible.append(char)
    text = "".join(visible).strip()
    if not text:
        raise ThinkingInputError(f"{name} ห้ามเว้นว่าง")
    if len(text) > maximum:
        raise ThinkingInputError(f"{name} ยาวได้ไม่เกิน {maximum} ตัวอักษร")
    return text


def _index_by_number(thoughts: list[dict[str, Any]], number: int) -> dict[str, Any] | None:
    if 1 <= number <= len(thoughts):
        item = thoughts[number - 1]
        if item.get("thoughtNumber") == number:
            return item
    return next((item for item in thoughts if item.get("thoughtNumber") == number), None)


class SequentialThinkingSession:
    """One process-local sequence with revisions, branches, and a final gate."""

    def __init__(self, default_total: int = DEFAULT_TOTAL_THOUGHTS):
        self.reset(total_thoughts=default_total)

    def reset(
        self,
        *,
        total_thoughts: int = DEFAULT_TOTAL_THOUGHTS,
        topic: str = "",
    ) -> dict[str, Any]:
        total = _positive_int(total_thoughts, "totalThoughts")
        cleaned_topic = ""
        if topic:
            cleaned_topic = _clean_text(topic, "หัวข้อ", MAX_TOPIC_CHARS)
        self.total_thoughts = total
        self.topic = cleaned_topic
        self.thoughts: list[dict[str, Any]] = []
        self.branches: dict[str, int] = {}
        self.final_answer: str | None = None
        return self.status()

    @property
    def thought_number(self) -> int:
        return len(self.thoughts)

    @property
    def complete(self) -> bool:
        return self.final_answer is not None

    def _active_latest(self, thought_type: str) -> dict[str, Any] | None:
        matches = [
            item for item in self.thoughts
            if item["thoughtType"] == thought_type and item.get("supersededBy") is None
        ]
        return max(matches, key=lambda item: item["thoughtNumber"], default=None)

    def _final_gate(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        hypothesis = self._active_latest("hypothesis")
        verification = self._active_latest("verification")
        if hypothesis is None:
            return hypothesis, verification, "ก่อนสรุป ต้องบันทึก hypothesis ด้วย /offline think hypothesis ..."
        if verification is None:
            return hypothesis, verification, "ก่อนสรุป ต้องบันทึก verification ด้วย /offline think verify ..."
        if verification["thoughtNumber"] <= hypothesis["thoughtNumber"]:
            return hypothesis, verification, "verification ต้องตามหลัง hypothesis ล่าสุด"
        verified_number = verification.get("verifiesThought")
        if verified_number is not None and verified_number != hypothesis["thoughtNumber"]:
            return hypothesis, verification, "verification ล่าสุดยังไม่ได้ตรวจ hypothesis ล่าสุด"
        return hypothesis, verification, None

    def status(self, *, include_thoughts: bool = False) -> dict[str, Any]:
        hypothesis, verification, gate_error = self._final_gate()
        if self.complete:
            session_status = "complete"
        elif not self.thoughts:
            session_status = "ready"
        elif self.thoughts[-1].get("nextThoughtNeeded") or self.thoughts[-1].get("needsMoreThoughts") is True:
            session_status = "in_progress"
        else:
            session_status = "paused"
        result: dict[str, Any] = {
            "sessionStatus": session_status,
            "topic": self.topic,
            "thoughtNumber": self.thought_number,
            "totalThoughts": self.total_thoughts,
            "nextThoughtNeeded": (
                self.thoughts[-1]["nextThoughtNeeded"] if self.thoughts else True
            ),
            "needsMoreThoughts": (
                self.thoughts[-1].get("needsMoreThoughts") if self.thoughts else None
            ),
            "hypothesisNumber": hypothesis["thoughtNumber"] if hypothesis else None,
            "verificationNumber": verification["thoughtNumber"] if verification else None,
            "readyToFinalize": not self.complete and gate_error is None,
            "finalizationReason": None if self.complete else gate_error,
            "finalAnswer": self.final_answer,
        }
        if include_thoughts:
            result["thoughts"] = [dict(item) for item in self.thoughts]
            result["branches"] = dict(self.branches)
        return result

    def set_estimate(self, total_thoughts: object) -> dict[str, Any]:
        if self.complete:
            raise ThinkingInputError("ลำดับนี้จบแล้ว; เริ่มลำดับใหม่ก่อนปรับจำนวน thought")
        total = _positive_int(total_thoughts, "totalThoughts")
        # The count is an estimate, but it should never be below work already done.
        self.total_thoughts = max(total, self.thought_number)
        return self.status()

    def submit(self, arguments: object) -> dict[str, Any]:
        if not isinstance(arguments, dict):
            raise ThinkingInputError("arguments ต้องเป็น object")
        extra_fields = set(arguments) - _ALLOWED_INPUT_FIELDS
        if extra_fields:
            names = ", ".join(sorted(str(name) for name in extra_fields))
            raise ThinkingInputError(f"พบ field ที่ไม่รองรับ: {names}")
        if self.complete:
            raise ThinkingInputError("ลำดับนี้มี final answer แล้ว; เริ่มโปรเซส MCP ใหม่หรือใช้ /offline think start")

        required = ("thought", "thoughtNumber", "totalThoughts", "nextThoughtNeeded")
        missing = [name for name in required if name not in arguments]
        if missing:
            raise ThinkingInputError("ขาด field ที่จำเป็น: " + ", ".join(missing))

        thought = _clean_text(arguments["thought"], "thought", MAX_THOUGHT_CHARS)
        number = _positive_int(arguments["thoughtNumber"], "thoughtNumber")
        expected_number = self.thought_number + 1
        if number != expected_number:
            raise ThinkingInputError(
                f"thoughtNumber ต้องต่อเนื่องเป็น {expected_number} (ได้รับ {number})"
            )
        estimate = _positive_int(arguments["totalThoughts"], "totalThoughts")
        estimate = max(estimate, number)
        next_needed_value = arguments["nextThoughtNeeded"]
        if type(next_needed_value) is not bool:
            raise ThinkingInputError("nextThoughtNeeded ต้องเป็น true หรือ false")
        next_needed = next_needed_value
        is_revision_value = arguments.get("isRevision", False)
        if type(is_revision_value) is not bool:
            raise ThinkingInputError("isRevision ต้องเป็น true หรือ false")
        is_revision = is_revision_value
        if "needsMoreThoughts" in arguments and type(arguments["needsMoreThoughts"]) is not bool:
            raise ThinkingInputError("needsMoreThoughts ต้องเป็น true หรือ false")
        needs_more = arguments.get("needsMoreThoughts")

        revises_value = arguments.get("revisesThought")
        if "revisesThought" in arguments and revises_value is None:
            raise ThinkingInputError("revisesThought ต้องเป็นเลข thought ไม่ใช่ null")
        revises_number = None
        target: dict[str, Any] | None = None
        if is_revision:
            if revises_value is None:
                raise ThinkingInputError("isRevision=true ต้องระบุ revisesThought")
            revises_number = _positive_int(revises_value, "revisesThought")
            target = _index_by_number(self.thoughts, revises_number)
            if target is None:
                raise ThinkingInputError(f"ไม่พบ thought หมายเลข {revises_number} ที่จะแก้")
            if target["thoughtType"] == "final":
                raise ThinkingInputError("ไม่สามารถแก้ final answer ที่ปิดลำดับแล้ว")
            if target.get("supersededBy") is not None:
                raise ThinkingInputError(
                    f"thought #{revises_number} ถูกแทนที่แล้ว; ให้แก้ thought #{target['supersededBy']} แทน"
                )
        elif revises_value is not None:
            raise ThinkingInputError("ต้องตั้ง isRevision=true เมื่อระบุ revisesThought")

        role_value = arguments.get("thoughtType")
        if "thoughtType" in arguments and not isinstance(role_value, str):
            raise ThinkingInputError("thoughtType ต้องเป็นข้อความ")
        if "thoughtType" in arguments:
            role = role_value
        else:
            role = target["thoughtType"] if target else "thought"
        if not isinstance(role, str) or role not in THOUGHT_TYPES:
            raise ThinkingInputError("thoughtType ต้องเป็น thought, hypothesis, verification หรือ final")

        verifies_value = arguments.get("verifiesThought")
        if "verifiesThought" in arguments and verifies_value is None:
            raise ThinkingInputError("verifiesThought ต้องเป็นเลข thought ไม่ใช่ null")
        verifies_number = None
        if verifies_value is not None:
            verifies_number = _positive_int(verifies_value, "verifiesThought")
            if role != "verification":
                raise ThinkingInputError("verifiesThought ใช้ได้กับ thoughtType=verification เท่านั้น")
            verified_target = _index_by_number(self.thoughts, verifies_number)
            if verified_target is None or verified_target["thoughtType"] != "hypothesis":
                raise ThinkingInputError("verifiesThought ต้องอ้าง thought ที่เป็น hypothesis")
            if verified_target.get("supersededBy") is not None:
                raise ThinkingInputError("hypothesis ที่ถูกแก้แล้วไม่ใช่ตัวล่าสุดสำหรับ verification")
            latest_hypothesis = self._active_latest("hypothesis")
            if latest_hypothesis and latest_hypothesis["thoughtNumber"] != verifies_number:
                raise ThinkingInputError("ให้ verification อ้างถึง hypothesis ล่าสุด")
        elif role == "verification" and target and target.get("verifiesThought") is not None:
            # A revision of a verification keeps its relationship unless the caller
            # explicitly supplies a different (valid) hypothesis number.
            verifies_number = target["verifiesThought"]

        branch_from_value = arguments.get("branchFromThought")
        if "branchFromThought" in arguments and branch_from_value is None:
            raise ThinkingInputError("branchFromThought ต้องเป็นเลข thought ไม่ใช่ null")
        branch_from = None
        if branch_from_value is not None:
            branch_from = _positive_int(branch_from_value, "branchFromThought")
            branch_source = _index_by_number(self.thoughts, branch_from)
            if branch_source is None:
                raise ThinkingInputError(f"ไม่พบ thought หมายเลข {branch_from} ที่ใช้เป็นต้น branch")
            if branch_source["thoughtType"] == "final":
                raise ThinkingInputError("ไม่สามารถแตก branch จาก final answer")

        branch_id_value = arguments.get("branchId")
        if "branchId" in arguments and branch_id_value is None:
            raise ThinkingInputError("branchId ต้องเป็นข้อความ ไม่ใช่ null")
        branch_id = None
        if branch_id_value is not None:
            if not isinstance(branch_id_value, str) or not _BRANCH_ID_RE.fullmatch(branch_id_value):
                raise ThinkingInputError("branchId ใช้ได้เฉพาะ A-Z, a-z, 0-9, จุด, ขีดกลาง หรือ underscore (ไม่เกิน 64 ตัว)")
            branch_id = branch_id_value
        elif target and target.get("branchId"):
            branch_id = target["branchId"]

        if branch_from is not None:
            if branch_id is None:
                raise ThinkingInputError("ต้องระบุ branchId เมื่อแตก branch จาก thought เดิม")
            declared_from = self.branches.get(branch_id)
            if declared_from is not None and declared_from != branch_from:
                raise ThinkingInputError(f"branchId {branch_id} ถูกผูกกับ thought {declared_from} แล้ว")
        elif branch_id is not None and branch_id not in self.branches:
            raise ThinkingInputError(f"ไม่พบ branchId {branch_id}; เริ่ม branch ด้วย branchFromThought ก่อน")

        if role == "final":
            if is_revision or branch_from is not None or branch_id is not None:
                raise ThinkingInputError("final answer ห้ามเป็น revision หรืออยู่ใน branch")
            if next_needed is not False:
                raise ThinkingInputError("final answer ต้องตั้ง nextThoughtNeeded=false")
            if needs_more is not False:
                raise ThinkingInputError("final answer ต้องระบุ needsMoreThoughts=false อย่างชัดเจน")
            _hypothesis, _verification, gate_error = self._final_gate()
            if gate_error:
                raise ThinkingInputError(gate_error)

        if role == "verification" and verifies_number is not None:
            verified_target = _index_by_number(self.thoughts, verifies_number)
            if verified_target is None or verified_target["thoughtType"] != "hypothesis":
                raise ThinkingInputError("verification ต้องอ้าง hypothesis ที่มีอยู่")
            if verified_target.get("supersededBy") is not None:
                raise ThinkingInputError("verification ต้องอ้าง hypothesis ล่าสุดที่ยัง active")
            latest_hypothesis = self._active_latest("hypothesis")
            if latest_hypothesis and latest_hypothesis["thoughtNumber"] != verifies_number:
                raise ThinkingInputError("ให้ verification อ้างถึง hypothesis ล่าสุด")

        # Commit only after all validation succeeds, so rejected calls do not
        # consume a thought number or partially alter branches/revisions.
        item = {
            "thought": thought,
            "thoughtNumber": number,
            "totalThoughts": estimate,
            "nextThoughtNeeded": next_needed,
            "isRevision": is_revision,
            "revisesThought": revises_number,
            "branchFromThought": branch_from,
            "branchId": branch_id,
            "needsMoreThoughts": needs_more,
            "thoughtType": role,
            "verifiesThought": verifies_number,
            "supersededBy": None,
        }
        if target is not None:
            target["supersededBy"] = number
        if branch_from is not None and branch_id is not None:
            self.branches.setdefault(branch_id, branch_from)
        self.thoughts.append(item)
        self.total_thoughts = estimate
        if role == "final":
            self.final_answer = thought

        hypothesis, verification, gate_error = self._final_gate()
        status = self.status()
        if role == "final":
            message = "Final answer accepted; this sequence is now closed."
        elif gate_error is None:
            message = "Thought recorded. A hypothesis and a later verification are ready for a single final answer."
        elif next_needed:
            message = "Thought recorded. Continue the sequence when ready."
        else:
            message = "Thought recorded. The sequence is paused; more steps may still be needed before a final answer."
        return {
            "accepted": True,
            "message": message,
            "sessionStatus": status["sessionStatus"],
            "thoughtNumber": number,
            "totalThoughts": self.total_thoughts,
            "nextThoughtNeeded": next_needed,
            "needsMoreThoughts": needs_more,
            "thoughtType": role,
            "isRevision": is_revision,
            "revisesThought": revises_number,
            "branchFromThought": branch_from,
            "branchId": branch_id,
            "verifiesThought": verifies_number,
            "hypothesisNumber": hypothesis["thoughtNumber"] if hypothesis else None,
            "verificationNumber": verification["thoughtNumber"] if verification else None,
            "readyToFinalize": role != "final" and gate_error is None,
            "finalAnswer": self.final_answer if role == "final" else None,
        }


TOOL_DEFINITION: dict[str, Any] = {
    "name": "sequentialthinking",
    "description": (
        "Record a local, structured thinking step. Supports revising earlier thoughts, "
        "branching, changing the estimated count, and signaling whether more thinking "
        "is needed. Before the single final answer, add a hypothesis and a later "
        "verification. State exists only in this MCP process and is never written to disk."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "thought": {
                "type": "string",
                "description": "The current thought, hypothesis, verification, or final answer.",
                "minLength": 1,
                "maxLength": MAX_THOUGHT_CHARS,
            },
            "thoughtNumber": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOTAL_THOUGHTS,
                "description": "One-based sequence number; each accepted call increments it by one.",
            },
            "totalThoughts": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOTAL_THOUGHTS,
                "description": "Estimated total; can be adjusted on every call.",
            },
            "nextThoughtNeeded": {
                "type": "boolean",
                "description": "Whether another thought step is expected after this one.",
            },
            "isRevision": {
                "type": "boolean",
                "description": "Set true when this step revises an earlier thought.",
            },
            "revisesThought": {
                "type": "integer",
                "minimum": 1,
                "description": "Earlier thought number being revised; required when isRevision is true.",
            },
            "branchFromThought": {
                "type": "integer",
                "minimum": 1,
                "description": "Earlier thought number from which a new branch starts.",
            },
            "branchId": {
                "type": "string",
                "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
                "description": "Stable ID for a branch; required with branchFromThought and reused on later branch steps.",
            },
            "needsMoreThoughts": {
                "type": "boolean",
                "description": "Whether more thinking remains necessary near a possible conclusion.",
            },
            "thoughtType": {
                "type": "string",
                "enum": list(THOUGHT_TYPES),
                "description": "Use hypothesis and verification before the one final answer.",
            },
            "verifiesThought": {
                "type": "integer",
                "minimum": 1,
                "description": "Optional hypothesis thought number this verification checks.",
            },
        },
        "required": ["thought", "thoughtNumber", "totalThoughts", "nextThoughtNeeded"],
        "additionalProperties": False,
    },
}

_SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_LATEST_PROTOCOL_VERSION = _SUPPORTED_PROTOCOL_VERSIONS[0]


def _json_rpc_result(request_id: object, result: object) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _json_rpc_error(request_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


class SequentialThinkingMCPServer:
    """Minimal MCP server implementing initialize, ping, and tools over stdio."""

    def __init__(self, session: SequentialThinkingSession | None = None):
        self.session = session or SequentialThinkingSession()

    def handle_message(self, raw_message: str | bytes) -> dict[str, Any] | None:
        try:
            if isinstance(raw_message, bytes):
                raw_message = raw_message.decode("utf-8")
            request = json.loads(raw_message)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _json_rpc_error(None, -32700, "Parse error")
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            request_id = request.get("id") if isinstance(request, dict) else None
            return _json_rpc_error(request_id, -32600, "Invalid Request")

        has_id = "id" in request
        request_id = request.get("id")
        method = request.get("method")
        if not isinstance(method, str):
            if has_id:
                return _json_rpc_error(request_id, -32600, "Invalid Request")
            return None
        if not has_id:
            # Notifications must not receive a JSON-RPC response.
            return None

        params = request.get("params", {})
        if not isinstance(params, dict):
            return _json_rpc_error(request_id, -32602, "Invalid params")

        if method == "initialize":
            requested_version = params.get("protocolVersion")
            protocol_version = (
                requested_version if requested_version in _SUPPORTED_PROTOCOL_VERSIONS
                else _LATEST_PROTOCOL_VERSION
            )
            return _json_rpc_result(request_id, {
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ai-again-sequential-thinking", "version": "1.0.0"},
                "instructions": (
                    "Local-only Sequential Thinking tool. No network access or disk persistence. "
                    "Each process holds one sequence; restart it to begin a new MCP sequence. "
                    "Record a hypothesis and a later verification before one final answer."
                ),
            })
        if method == "ping":
            return _json_rpc_result(request_id, {})
        if method == "tools/list":
            return _json_rpc_result(request_id, {"tools": [TOOL_DEFINITION]})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if name != TOOL_DEFINITION["name"]:
                return _json_rpc_result(request_id, _tool_result({
                    "accepted": False,
                    "error": f"Unknown tool: {name}",
                    "sessionStatus": self.session.status()["sessionStatus"],
                }, is_error=True))
            try:
                outcome = self.session.submit(arguments)
            except ThinkingInputError as exc:
                outcome = {
                    "accepted": False,
                    "error": str(exc),
                    "sessionStatus": self.session.status()["sessionStatus"],
                    "thoughtNumber": self.session.thought_number,
                    "totalThoughts": self.session.total_thoughts,
                    "readyToFinalize": self.session.status()["readyToFinalize"],
                }
                return _json_rpc_result(request_id, _tool_result(outcome, is_error=True))
            return _json_rpc_result(request_id, _tool_result(outcome))
        if method in {"notifications/initialized", "notifications/cancelled", "notifications/progress"}:
            # Be liberal if a client accidentally attaches an id to a notification.
            return _json_rpc_result(request_id, {})
        return _json_rpc_error(request_id, -32601, f"Method not found: {method}")

    def handle_line(self, line: str | bytes) -> str | None:
        response = self.handle_message(line)
        return json.dumps(response, ensure_ascii=False, separators=(",", ":")) if response is not None else None


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    """Serve UTF-8 newline-delimited JSON-RPC without logging to stdout."""
    input_stream = stdin if stdin is not None else getattr(sys.stdin, "buffer", sys.stdin)
    output_stream = stdout if stdout is not None else getattr(sys.stdout, "buffer", sys.stdout)
    server = SequentialThinkingMCPServer()
    for line in input_stream:
        if not line.strip():
            continue
        response = server.handle_line(line)
        if response is None:
            continue
        payload = (response + "\n").encode("utf-8")
        try:
            output_stream.write(payload)
        except TypeError:
            # TextIO fixtures are convenient for unit tests; real MCP stdio
            # always uses the UTF-8 byte streams above.
            output_stream.write(payload.decode("utf-8"))
        output_stream.flush()


def _cli_help() -> str:
    return (
        "AI Again Sequential Thinking MCP server (local stdio; no network or disk writes)\n"
        "Run: python sequential_thinking.py"
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_cli_help())
        return 0
    if args:
        print(_cli_help(), file=sys.stderr)
        return 2
    serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
