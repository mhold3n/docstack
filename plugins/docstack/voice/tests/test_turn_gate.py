"""Tests for the docs-turn voice gate and the review receipts it reads.

Agent note: the gate (plugins/docstack/hooks/voice-turn-gate.py) decides from a
transcript and from receipt files. These tests build small transcripts in code,
write receipts into a temp voice root, and assert the hook response. The last
test runs the real server job runner, so the receipt format is checked against
the gate's reader, not against a copy of it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parent
MCP = TESTS.parents[0] / "mcp"
LIB = TESTS.parents[0] / "lib"
GATE_PATH = TESTS.parents[1] / "hooks" / "voice-turn-gate.py"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(MCP))

import server  # noqa: E402

_spec = importlib.util.spec_from_file_location("voice_turn_gate", GATE_PATH)
assert _spec is not None and _spec.loader is not None
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

DRAFT = " ".join(["plainly"] * 70)
SHORT = "Done. Want me to continue?"
SKILL_PROMPT = "<user_query>\nwrite the methods section\n</user_query>\nSkill Name: docs-mode\nPath: /x/SKILL.md"


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "message": {"content": [{"type": "text", "text": text}]}}


def assistant(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"role": "assistant", "message": {"content": list(blocks)}}


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def tool(name: str, inp: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "name": name, "input": inp}


def start(draft: str, path: str = "methods.md") -> dict[str, Any]:
    return tool(
        "CallDynamicTool",
        {
            "namespace": "plugin-docstack-voice",
            "toolName": "start_review",
            "arguments": {"text": draft, "path": path},
        },
    )


def poll(job_id: str) -> dict[str, Any]:
    return tool(
        "CallDynamicTool",
        {
            "namespace": "plugin-docstack-voice",
            "toolName": "get_review",
            "arguments": {"job_id": job_id, "wait_sec": 40},
        },
    )


def sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class GateFixture(unittest.TestCase):
    """Temp voice root and transcript directory, plus receipt and transcript helpers."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "voice"
        self.root.mkdir()
        self.transcript = Path(self._tmp.name) / "t.jsonl"

    def write_transcript(self, entries: list[dict[str, Any]]) -> None:
        self.transcript.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8"
        )

    def write_receipt(
        self, job_id: str, draft: str, status: str, reason: str | None = None
    ) -> None:
        directory = gate.receipt_dir(self.root)
        directory.mkdir(parents=True, exist_ok=True)
        receipt: dict[str, Any] = {
            "job_id": job_id,
            "status": status,
            "text_sha256": sha(draft),
        }
        if reason:
            receipt["reason"] = reason
        (directory / f"{job_id}.json").write_text(json.dumps(receipt), encoding="utf-8")

    def decide(self, **extra: Any) -> dict[str, Any]:
        """Run the gate's decision on the fixture transcript against the temp root."""
        payload: dict[str, Any] = {
            "status": "completed",
            "loop_count": 0,
            "transcript_path": str(self.transcript),
        }
        payload.update(extra)
        old = os.environ.get("CURSOR_VOICE_ROOT")
        os.environ["CURSOR_VOICE_ROOT"] = str(self.root)
        self.addCleanup(lambda: _restore_env(old))
        return gate.decide(payload)


def _restore_env(old: str | None) -> None:
    if old is None:
        os.environ.pop("CURSOR_VOICE_ROOT", None)
    else:
        os.environ["CURSOR_VOICE_ROOT"] = old


class GateDecisionTest(GateFixture):
    def test_governed_draft_without_review_gets_followup(self) -> None:
        self.write_transcript([user(SKILL_PROMPT), assistant(text(DRAFT))])
        response = self.decide()
        self.assertIn("followup_message", response)
        self.assertIn("no start_review call", response["followup_message"])

    def test_completed_polled_review_of_final_draft_passes(self) -> None:
        job = "job1"
        self.write_receipt(job, DRAFT, "done")
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(DRAFT), start(DRAFT)),
                assistant(poll(job)),
            ]
        )
        self.assertEqual(self.decide(), {})

    def test_failed_review_reports_reason(self) -> None:
        self.write_receipt(
            "job2", DRAFT, "failed", reason="RuntimeError: model timeout"
        )
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(DRAFT), start(DRAFT), poll("job2")),
            ]
        )
        response = self.decide()
        self.assertIn(
            "the review failed: RuntimeError: model timeout",
            response["followup_message"],
        )

    def test_finished_but_never_polled_is_not_passed(self) -> None:
        self.write_receipt("job3", DRAFT, "done")
        self.write_transcript(
            [user(SKILL_PROMPT), assistant(text(DRAFT), start(DRAFT))]
        )
        response = self.decide()
        self.assertIn("get_review was not called", response["followup_message"])

    def test_edit_after_review_is_not_passed(self) -> None:
        reviewed = DRAFT
        edited = DRAFT + " extra"
        self.write_receipt("job4", reviewed, "done")
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(edited), start(reviewed), poll("job4")),
                assistant(text(edited)),
            ]
        )
        # The last draft sent for review is still the reviewed one. The hook passes it.
        self.assertEqual(self.decide(), {})
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(reviewed), start(reviewed), poll("job4")),
                assistant(text(edited)),
                assistant(start(edited)),
            ]
        )
        response = self.decide()
        self.assertIn("has not finished", response["followup_message"])

    def test_ungoverned_draft_is_ignored(self) -> None:
        self.write_transcript([user("write me a status note"), assistant(text(DRAFT))])
        self.assertEqual(self.decide(), {})

    def test_short_reply_in_governed_turn_is_ignored(self) -> None:
        self.write_transcript([user(SKILL_PROMPT), assistant(text(SHORT))])
        self.assertEqual(self.decide(), {})

    def test_long_write_body_counts_as_draft(self) -> None:
        write = tool("Write", {"path": "methods.md", "contents": DRAFT})
        self.write_transcript([user(SKILL_PROMPT), assistant(write)])
        self.assertIn("followup_message", self.decide())

    def test_read_of_governed_skill_scopes_turn(self) -> None:
        read = tool("Read", {"path": "/x/plugins/docstack/skills/docs-mode/SKILL.md"})
        self.write_transcript(
            [user("write the methods section"), assistant(read, text(DRAFT))]
        )
        self.assertIn("followup_message", self.decide())

    def test_new_real_prompt_resets_scope(self) -> None:
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(DRAFT)),
                user("thanks, now a status note"),
                assistant(text(DRAFT)),
            ]
        )
        self.assertEqual(self.decide(), {})

    def test_followup_turn_stays_governed(self) -> None:
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(DRAFT)),
                user(
                    f"{gate.GATE_PREFIX} this docs turn ends without a completed review"
                ),
                assistant(text(DRAFT)),
            ]
        )
        self.assertIn("followup_message", self.decide(loop_count=1))

    def test_loop_cap_stops_the_gate(self) -> None:
        self.write_transcript([user(SKILL_PROMPT), assistant(text(DRAFT))])
        self.assertEqual(self.decide(loop_count=gate.MAX_GATE_LOOPS), {})

    def test_aborted_stop_is_not_gated(self) -> None:
        self.write_transcript([user(SKILL_PROMPT), assistant(text(DRAFT))])
        self.assertEqual(self.decide(status="aborted"), {})

    def test_malformed_transcript_line_is_skipped(self) -> None:
        self.transcript.write_text(
            "not json\n"
            + json.dumps(user(SKILL_PROMPT))
            + "\n"
            + json.dumps(assistant(text(DRAFT)))
            + "\n",
            encoding="utf-8",
        )
        self.assertIn("followup_message", self.decide())


class GateProcessTest(unittest.TestCase):
    """The script is run as Cursor runs it: JSON on stdin, one JSON object on stdout."""

    def test_garbage_stdin_fails_open_with_empty_object(self) -> None:
        result = subprocess.run(
            [sys.executable, str(GATE_PATH)],
            input="not json at all",
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {})
        self.assertIn("internal error", result.stderr)


class ReceiptFromServerTest(GateFixture):
    """A real server job writes a receipt that the gate then reads."""

    def setUp(self) -> None:
        super().setUp()
        self._orig_root = server.ROOT
        server.ROOT = self.root
        self.addCleanup(setattr, server, "ROOT", self._orig_root)
        self._orig_review = server.voice_core.review_text
        self.addCleanup(setattr, server.voice_core, "review_text", self._orig_review)
        server._JOBS.clear()
        self.addCleanup(server._JOBS.clear)

    def run_job(self, fake: Any, draft: str) -> str:
        server.voice_core.review_text = fake
        job_id = server._job_id_for("methods.md", draft)
        with server._JOBS_LOCK:
            server._JOBS[job_id] = {"status": "running", "started": time.time()}
        server._run_job(job_id, draft, "methods.md")
        return job_id

    def test_done_job_writes_receipt_and_gate_passes(self) -> None:
        job_id = self.run_job(
            lambda text, path, root: {"zone": {}, "violations": []}, DRAFT
        )
        receipt = json.loads(
            (gate.receipt_dir(self.root) / f"{job_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(receipt["status"], "done")
        self.assertEqual(receipt["text_sha256"], sha(DRAFT))
        self.assertNotIn("violations", receipt)
        self.write_transcript(
            [
                user(SKILL_PROMPT),
                assistant(text(DRAFT), start(DRAFT)),
                assistant(poll(job_id)),
            ]
        )
        self.assertEqual(self.decide(), {})

    def test_raising_job_writes_failed_receipt_with_reason(self) -> None:
        def boom(text: str, path: str, root: Any) -> dict[str, Any]:
            raise RuntimeError("agent exited 1")

        job_id = self.run_job(boom, DRAFT)
        receipt = json.loads(
            (gate.receipt_dir(self.root) / f"{job_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(receipt["status"], "failed")
        self.assertIn("agent exited 1", receipt["reason"])

    def test_result_with_error_key_is_recorded_as_failed(self) -> None:
        job_id = self.run_job(lambda text, path, root: {"error": "empty_corpus"}, DRAFT)
        receipt = json.loads(
            (gate.receipt_dir(self.root) / f"{job_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["reason"], "empty_corpus")

    def test_receipt_write_error_goes_to_stderr_not_stdout(self) -> None:
        blocked = Path(self._tmp.name) / "file-not-dir"
        blocked.write_text("x", encoding="utf-8")
        server.ROOT = blocked
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.run_job(lambda text, path, root: {"zone": {}}, DRAFT)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("review receipt not written", err.getvalue())


if __name__ == "__main__":
    unittest.main()
