from __future__ import annotations

import json
import subprocess
from copy import deepcopy
import sys
import unittest
from pathlib import Path
from unittest import mock

import main
import schema
import sequential_thinking


ROOT = Path(__file__).resolve().parents[1]


def _call(
    session: sequential_thinking.SequentialThinkingSession,
    thought: str,
    number: int,
    *,
    total: int = 4,
    next_needed: bool = True,
    **fields,
):
    return session.submit({
        "thought": thought,
        "thoughtNumber": number,
        "totalThoughts": total,
        "nextThoughtNeeded": next_needed,
        **fields,
    })


class SequentialThinkingSessionTests(unittest.TestCase):
    def test_estimate_is_adjustable_and_never_below_work_already_done(self):
        session = sequential_thinking.SequentialThinkingSession()
        self.assertEqual(session.status()["totalThoughts"], 4)
        _call(session, "First note", 1, total=2)
        _call(session, "Second note", 2, total=2)
        adjusted = session.set_estimate(1)
        self.assertEqual(adjusted["totalThoughts"], 2)
        continued = _call(session, "Third note", 3, total=1)
        self.assertEqual(continued["thoughtNumber"], 3)
        self.assertEqual(continued["totalThoughts"], 3)

    def test_revision_preserves_old_entry_and_branches_require_stable_ids(self):
        session = sequential_thinking.SequentialThinkingSession()
        _call(session, "Initial estimate", 1)
        _call(session, "Corrected estimate", 2, isRevision=True, revisesThought=1)
        self.assertEqual(session.thoughts[0]["supersededBy"], 2)
        self.assertTrue(session.thoughts[1]["isRevision"])
        self.assertEqual(session.thoughts[1]["revisesThought"], 1)

        _call(session, "Alternate path", 3, branchFromThought=1, branchId="alternative")
        _call(session, "Continue alternate path", 4, branchId="alternative")
        self.assertEqual(session.branches, {"alternative": 1})
        self.assertEqual(session.thoughts[2]["branchFromThought"], 1)
        self.assertEqual(session.thoughts[3]["branchId"], "alternative")
        with self.assertRaises(sequential_thinking.ThinkingInputError):
            _call(session, "Unknown branch", 5, branchId="missing")
        self.assertEqual(session.thought_number, 4, "rejected calls must not consume a number")

    def test_final_requires_hypothesis_then_verification_and_is_single_use(self):
        session = sequential_thinking.SequentialThinkingSession()
        with self.assertRaisesRegex(sequential_thinking.ThinkingInputError, "hypothesis"):
            _call(session, "Premature answer", 1, next_needed=False, thoughtType="final", needsMoreThoughts=False)
        self.assertEqual(session.thought_number, 0)

        _call(session, "Hypothesis: a local cache is involved", 1, thoughtType="hypothesis")
        with self.assertRaisesRegex(sequential_thinking.ThinkingInputError, "verification"):
            _call(session, "Answer before checking", 2, next_needed=False, thoughtType="final", needsMoreThoughts=False)
        _call(
            session,
            "Verified using the local fixture",
            2,
            next_needed=False,
            thoughtType="verification",
            verifiesThought=1,
            needsMoreThoughts=False,
        )
        with self.assertRaisesRegex(sequential_thinking.ThinkingInputError, "needsMoreThoughts"):
            _call(session, "Unsignaled final", 3, next_needed=False, thoughtType="final")
        final = _call(
            session,
            "One final answer",
            3,
            next_needed=False,
            thoughtType="final",
            needsMoreThoughts=False,
        )
        self.assertTrue(final["accepted"])
        self.assertFalse(final["readyToFinalize"])
        self.assertEqual(final["finalAnswer"], "One final answer")
        self.assertEqual(final["sessionStatus"], "complete")
        with self.assertRaisesRegex(sequential_thinking.ThinkingInputError, "final answer"):
            _call(session, "Another final", 4, thoughtType="final", next_needed=False, needsMoreThoughts=False)

    def test_new_or_revised_hypothesis_requires_a_later_verification(self):
        session = sequential_thinking.SequentialThinkingSession()
        _call(session, "Hypothesis one", 1, thoughtType="hypothesis")
        _call(
            session, "Checked one", 2, thoughtType="verification", verifiesThought=1,
            next_needed=False, needsMoreThoughts=False,
        )
        _call(session, "Revised hypothesis", 3, isRevision=True, revisesThought=1)
        self.assertEqual(session.thoughts[2]["thoughtType"], "hypothesis")
        with self.assertRaisesRegex(sequential_thinking.ThinkingInputError, "verification"):
            _call(session, "Final too soon", 4, thoughtType="final", next_needed=False, needsMoreThoughts=False)
        _call(
            session, "Checked revised hypothesis", 4, thoughtType="verification", verifiesThought=3,
            next_needed=False, needsMoreThoughts=False,
        )
        final = _call(
            session, "Verified final", 5, thoughtType="final", next_needed=False,
            needsMoreThoughts=False,
        )
        self.assertEqual(final["finalAnswer"], "Verified final")

    def test_strict_types_sequential_numbers_and_text_bounds(self):
        session = sequential_thinking.SequentialThinkingSession()
        invalid_requests = [
            {"thought": "x", "thoughtNumber": True, "totalThoughts": 4, "nextThoughtNeeded": True},
            {"thought": "x", "thoughtNumber": 1, "totalThoughts": 4, "nextThoughtNeeded": 1},
            {"thought": "x", "thoughtNumber": 2, "totalThoughts": 4, "nextThoughtNeeded": True},
        ]
        for request in invalid_requests:
            with self.subTest(request=request), self.assertRaises(sequential_thinking.ThinkingInputError):
                session.submit(request)
        self.assertEqual(session.thought_number, 0)
        cleaned = _call(session, "\x1b[31mvisible", 1)
        self.assertNotIn("\x1b", session.thoughts[0]["thought"])
        self.assertEqual(cleaned["thoughtNumber"], 1)


class SequentialThinkingMCPTests(unittest.TestCase):
    def test_mcp_schema_exposes_standard_fields_and_local_metadata(self):
        schema = sequential_thinking.TOOL_DEFINITION["inputSchema"]
        self.assertEqual(
            schema["required"],
            ["thought", "thoughtNumber", "totalThoughts", "nextThoughtNeeded"],
        )
        self.assertTrue({
            "isRevision", "revisesThought", "branchFromThought", "branchId", "needsMoreThoughts",
            "thoughtType", "verifiesThought",
        }.issubset(schema["properties"]))
        self.assertIn("never written to disk", sequential_thinking.TOOL_DEFINITION["description"])

    def test_stdio_protocol_initializes_lists_tools_and_completes_one_sequence(self):
        def request(identifier: int, method: str, params: dict | None = None) -> str:
            message = {"jsonrpc": "2.0", "id": identifier, "method": method}
            if params is not None:
                message["params"] = params
            return json.dumps(message, ensure_ascii=False)

        def call(identifier: int, number: int, text: str, role: str, **extra) -> str:
            arguments = {
                "thought": text,
                "thoughtNumber": number,
                "totalThoughts": 3,
                "nextThoughtNeeded": role not in {"verification", "final"},
                "thoughtType": role,
            }
            arguments.update(extra)
            return request(identifier, "tools/call", {"name": "sequentialthinking", "arguments": arguments})

        messages = [
            request(1, "initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "offline-test", "version": "1.0"},
            }),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            request(2, "tools/list"),
            call(3, 1, "Hypothesis", "hypothesis"),
            call(4, 2, "Verification", "verification", verifiesThought=1, needsMoreThoughts=False),
            call(5, 3, "Final answer", "final", needsMoreThoughts=False),
        ]
        completed = subprocess.run(
            [sys.executable, str(ROOT / "sequential_thinking.py")],
            cwd=ROOT,
            input="\n".join(messages) + "\n",
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        responses = [json.loads(line) for line in completed.stdout.splitlines()]
        self.assertEqual([item["id"] for item in responses], [1, 2, 3, 4, 5])
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-06-18")
        tools = responses[1]["result"]["tools"]
        self.assertEqual([item["name"] for item in tools], ["sequentialthinking"])
        self.assertTrue(responses[2]["result"]["structuredContent"]["accepted"])
        self.assertTrue(responses[3]["result"]["structuredContent"]["accepted"])
        final = responses[4]["result"]["structuredContent"]
        self.assertTrue(final["accepted"])
        self.assertEqual(final["finalAnswer"], "Final answer")
        self.assertTrue(responses[4]["result"]["isError"] is False)

    def test_invalid_mcp_call_is_reported_as_tool_error_without_consuming_sequence(self):
        server = sequential_thinking.SequentialThinkingMCPServer()
        line = json.dumps({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "sequentialthinking", "arguments": {"thought": "missing fields"}},
        })
        response = server.handle_message(line)
        result = response["result"]
        self.assertTrue(result["isError"])
        self.assertFalse(result["structuredContent"]["accepted"])
        self.assertEqual(server.session.thought_number, 0)


class SequentialThinkingAppTests(unittest.TestCase):
    def make_app(self) -> main.App:
        db = {
            "memory": schema.new_memory(),
            "knowledge": schema.new_knowledge(),
            "skills": schema.new_skills(),
            "user": schema.new_user(),
        }
        with mock.patch.object(main.user_settings, "load", return_value={}):
            return main.App(
                db,
                osiris_context={},
                online_research=False,
                online_google_search=False,
                online_public_ai=False,
                online_motozmo=False,
            )

    def test_offline_command_supports_start_estimate_hypothesis_verify_and_final(self):
        app = self.make_app()
        db_before = deepcopy(app.db)
        menu, _ = app.handle("/offline think")
        self.assertIn("hypothesis", menu)
        self.assertIn("verification", menu)
        started, _ = app.handle("/offline think start 3 local review")
        self.assertIn("จำนวน thought โดยประมาณ 3", started)
        estimate, _ = app.handle("/offline think estimate 4")
        self.assertIn("เป็น 4 thought", estimate)
        hypothesis, _ = app.handle("/offline think hypothesis use a local fixture")
        self.assertIn("hypothesis thought #1/4", hypothesis)
        verification, _ = app.handle("/offline think verify fixture confirms it")
        self.assertIn("verification thought #2/4", verification)
        final, _ = app.handle("/offline think final The local fixture confirms the result")
        self.assertIn("final answer หนึ่งคำตอบ", final)
        self.assertIn("The local fixture confirms the result", final)
        status, _ = app.handle("/offline think status")
        self.assertIn("สถานะ complete", status)
        self.assertEqual(app.db, db_before, "thoughts must not enter persistent RCMB data")

    def test_offline_cli_mode_skips_startup_sync_and_external_sources(self):
        db = {
            "memory": schema.new_memory(),
            "knowledge": schema.new_knowledge(),
            "skills": schema.new_skills(),
            "user": schema.new_user(),
        }
        with (
            mock.patch.object(main.session_startup, "on_session_start") as startup_hook,
            mock.patch.object(main.storage, "acquire_lock", return_value=True),
            mock.patch.object(main.storage, "release_lock"),
            mock.patch.object(main.storage, "load_all", return_value=db),
            mock.patch.object(main.maintenance, "cleanup_stale_artifacts", return_value={
                "removed_count": 0, "removed_bytes": 0,
            }),
            mock.patch.object(main, "run_cli", return_value=0) as run_cli,
        ):
            self.assertEqual(main.main(["--offline"]), 0)
        startup_hook.assert_not_called()
        run_cli.assert_called_once_with(db, offline_mode=True)
        with (
            mock.patch.object(main.ai_tools_cli, "list_models") as online_catalog,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(main.main(["--offline", "--ai-tools"]), 2)
        online_catalog.assert_not_called()

        with (
            mock.patch.object(main.user_settings, "load", return_value={}),
            mock.patch.object(main.osiris, "fetch_session_snapshot", side_effect=AssertionError("offline app fetched OSIRIS")),
        ):
            app = main._make_app(db, offline_mode=True)
        self.assertFalse(app.online_research)
        self.assertFalse(app.online_google_search)
        self.assertFalse(app.online_public_ai)
        self.assertFalse(app.online_motozmo)
        self.assertTrue(app.offline_mode)
        blocked_commands = {
            "news", "wiki", "translate", "cloud", "ai-tools", "draw", "music", "shell", "session-start",
        }
        blocked_handler = mock.Mock(side_effect=AssertionError("offline mode reached a network handler"))
        routes = [
            "/news query", "/wiki refresh topic", "/translate hello", "/cloud sync",
            "/ai-tools models", "/draw prompt", "/music prompt", "/shell ping example.test",
            "/session-start",
        ]
        with mock.patch.dict(main.COMMANDS, {name: blocked_handler for name in blocked_commands}):
            for command in routes:
                reply, _ = app.handle(command)
                self.assertIn("ปิด /", reply, command)
        blocked_handler.assert_not_called()

    def test_offline_final_is_blocked_until_verification_and_reset_is_local(self):
        app = self.make_app()
        app.handle("/offline think start 2 local-only")
        app.handle("/offline think hypothesis expected value")
        blocked, _ = app.handle("/offline think final too early")
        self.assertIn("verification", blocked)
        verify, _ = app.handle("/offline think verify checked value")
        self.assertIn("verification", verify)
        final, _ = app.handle("/offline think final accepted")
        self.assertIn("รับ final answer", final)
        reset, _ = app.handle("/offline think reset 2 new local task")
        # Reset accepts a fresh estimate and starts with no prior thought.
        self.assertIn("เริ่มลำดับ Sequential Thinking ใหม่", reset)
        self.assertEqual(app.sequential_thinking.thought_number, 0)


if __name__ == "__main__":
    unittest.main()
