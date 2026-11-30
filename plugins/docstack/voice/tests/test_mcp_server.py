"""Regression tests for the voice MCP stdio server and JSON-RPC transport.

Agent note. Run from ``plugins/docstack``:

    CURSOR_VOICE_ROOT=/tmp/swarm-b-server-root \\
      /Users/maxholden/.cursor/voice/.venv/bin/python -m unittest \\
      voice/tests/test_mcp_server.py

These tests exist because an adversarial review of the voice MCP found real
failures: a child setting ``O_NONBLOCK`` on the inherited stdin pipe made
``read_message`` treat "no data yet" as EOF; malformed frames killed or hung
the process; ``wait_sec`` of 0 was rewritten to 25; job ids collided on an
embedded NUL; the in-memory job table grew without bound; and the
``get_review`` tool description omitted statuses the handler already returns.

Intended vs observed:
  * Transport must wait (via ``select``) when the fd is non-blocking and empty.
    Observed-before-fix: ``BufferedReader.read`` returned ``None``, treated as EOF.
  * A bad frame must yield a JSON-RPC error and leave the process serving.
    Observed-before-fix: ``json.loads`` / ``int`` / a batch starting with ``[``
    crashed or blocked the server forever.
  * ``wait_sec`` 0 is a non-blocking poll; missing ``wait_sec`` still defaults
    to 25 and the wait is capped. Observed-before-fix: ``or 25`` ignored 0.
"""

from __future__ import annotations

import json
import math
import os
import select
import subprocess
import tempfile
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Any

LIB = Path(__file__).resolve().parents[1] / "lib"
MCP = Path(__file__).resolve().parents[1] / "mcp"
SERVER_PY = MCP / "server.py"
# Agent note: subprocess servers run under the interpreter that runs this test, so the
# tests need no hard-coded venv. The corpus root defaults to the live one, as the server does.
PYTHON = sys.executable
VOICE_ROOT = os.environ.get("CURSOR_VOICE_ROOT", str(Path.home() / ".cursor" / "voice"))

sys.path.insert(0, str(LIB))
sys.path.insert(0, str(MCP))

import server  # noqa: E402
import voice_core  # noqa: E402

# JSON-RPC 2.0 codes the transport must use when the frame itself is unusable.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600


def _rpc_bytes_content_length(msg: dict[str, Any]) -> bytes:
    """Frame ``msg`` the way acceptance tests speak (Content-Length headers)."""
    data = json.dumps(msg, separators=(",", ":")).encode()
    return f"Content-Length: {len(data)}\r\n\r\n".encode() + data


def _rpc_bytes_ndjson(msg: dict[str, Any]) -> bytes:
    """Frame ``msg`` the way Cursor speaks (one object plus newline)."""
    return json.dumps(msg, separators=(",", ":")).encode() + b"\n"


class _ServerProc:
    """One voice MCP server subprocess driven over stdio.

    Agent note: stdout is read with ``os.read`` on the pipe fd so a hang on a
    batch frame fails this test via timeout instead of blocking unittest. Do
    not mix ``proc.stdout.read`` with ``os.read`` on the same fd.
    """

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [PYTHON, str(SERVER_PY)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "CURSOR_VOICE_ROOT": VOICE_ROOT},
        )
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        self._out_fd = self.proc.stdout.fileno()

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        self.proc.wait(timeout=5)

    def send_raw(self, data: bytes) -> None:
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send_cl(self, msg: dict[str, Any]) -> None:
        self.send_raw(_rpc_bytes_content_length(msg))

    def send_ndjson(self, msg: dict[str, Any]) -> None:
        self.send_raw(_rpc_bytes_ndjson(msg))

    def _recv(self, n: int, deadline: float) -> bytes:
        """Read ``n`` bytes or raise TimeoutError / EOFError."""
        buf = bytearray()
        while len(buf) < n:
            remain = deadline - time.time()
            if remain <= 0:
                raise TimeoutError("timed out waiting for MCP stdout")
            ready, _, _ = select.select([self._out_fd], [], [], remain)
            if not ready:
                raise TimeoutError("timed out waiting for MCP stdout")
            chunk = os.read(self._out_fd, n - len(buf))
            if chunk == b"":
                err = b""
                try:
                    err = self.proc.stderr.read() if self.proc.stderr else b""
                except OSError:
                    pass
                raise EOFError(
                    f"server closed stdout (exit={self.proc.poll()!r}) stderr={err!r}"
                )
            buf += chunk
        return bytes(buf)

    def read_rpc(self, timeout: float = 5.0) -> dict[str, Any]:
        """Read one response, NDJSON or Content-Length, whichever arrives."""
        deadline = time.time() + timeout
        first = self._recv(1, deadline)
        if first in b"{[":
            buf = bytearray(first)
            while not buf.endswith(b"\n"):
                buf += self._recv(1, deadline)
            return json.loads(bytes(buf))
        header = bytearray(first)
        while not header.endswith(b"\r\n\r\n"):
            header += self._recv(1, deadline)
        length = 0
        for line in header.decode("utf-8").split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        body = self._recv(length, deadline) if length else b""
        return json.loads(body.decode("utf-8"))

    def assert_alive(self, test: unittest.TestCase) -> None:
        code = self.proc.poll()
        if code is not None:
            err = b""
            try:
                err = self.proc.stderr.read() if self.proc.stderr else b""
            except OSError:
                pass
            test.fail(f"server exited with {code}; stderr={err!r}")


class NonblockingStdinTest(unittest.TestCase):
    """Item 1: non-blocking inherited stdin is 'no data yet', not EOF."""

    def test_read_message_waits_after_sibling_sets_nonblock(self) -> None:
        """Sibling sets O_NONBLOCK on the shared stdin; a later frame still arrives.

        Repro of the Cursor ``agent`` CLI: it sets O_NONBLOCK on any inherited
        pipe while it runs. The open-file-description flag is shared, so the
        MCP stdin becomes non-blocking. ``read_message`` must wait with select
        and return the message, not treat the empty non-blocking read as EOF.
        """
        reader_src = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(MCP)!r})\n"
            "import stdio_rpc\n"
            "msg = stdio_rpc.read_message()\n"
            "sys.stdout.buffer.write(json.dumps({'msg': msg}).encode() + b'\\n')\n"
            "sys.stdout.buffer.flush()\n"
        )
        blocker_src = (
            "import fcntl, os, time\n"
            "flags = fcntl.fcntl(0, fcntl.F_GETFL)\n"
            "fcntl.fcntl(0, fcntl.F_SETFL, flags | os.O_NONBLOCK)\n"
            "time.sleep(0.05)\n"
        )
        stdin_r, stdin_w = os.pipe()
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        reader = None
        blocker = None
        try:
            # Sibling must set O_NONBLOCK on the shared open-file-description
            # before read_message issues its first read. A read already blocked
            # in the kernel is not turned into EAGAIN by a later fcntl.
            blocker = subprocess.Popen(
                [PYTHON, "-c", blocker_src],
                stdin=stdin_r,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            blocker.wait(timeout=5)
            reader = subprocess.Popen(
                [PYTHON, "-c", reader_src],
                stdin=stdin_r,
                stdout=out_w,
                stderr=err_w,
                close_fds=True,
            )
            os.close(stdin_r)
            stdin_r = -1
            os.close(out_w)
            out_w = -1
            os.close(err_w)
            err_w = -1
            time.sleep(0.25)
            self.assertIsNone(
                reader.poll(),
                "read_message returned as if stdin hit EOF after O_NONBLOCK",
            )
            payload = _rpc_bytes_ndjson(
                {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )
            os.write(stdin_w, payload)
            os.close(stdin_w)
            stdin_w = -1
            deadline = time.time() + 5.0
            buf = bytearray()
            while b"\n" not in buf:
                remain = deadline - time.time()
                if remain <= 0:
                    err = os.read(err_r, 4096) if err_r >= 0 else b""
                    self.fail(f"reader did not print a result; stderr={err!r}")
                ready, _, _ = select.select([out_r], [], [], remain)
                if not ready:
                    err = os.read(err_r, 4096) if err_r >= 0 else b""
                    self.fail(f"reader did not print a result; stderr={err!r}")
                chunk = os.read(out_r, 4096)
                if chunk == b"":
                    err = os.read(err_r, 4096) if err_r >= 0 else b""
                    self.fail(
                        f"reader exited without a result; "
                        f"exit={reader.poll()!r} stderr={err!r} got={buf!r}"
                    )
                buf += chunk
            line = bytes(buf).split(b"\n", 1)[0]
            got = json.loads(line.decode())
            self.assertEqual(got["msg"]["method"], "ping")
            self.assertEqual(got["msg"]["id"], 1)
        finally:
            for fd in (stdin_r, stdin_w, out_r, out_w, err_r, err_w):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            if blocker is not None and blocker.poll() is None:
                blocker.kill()
            if reader is not None and reader.poll() is None:
                reader.kill()
                reader.wait(timeout=5)


class MalformedInputTest(unittest.TestCase):
    """Item 2: bad frames become JSON-RPC errors; the process keeps serving."""

    def setUp(self) -> None:
        self.srv = _ServerProc()
        self.addCleanup(self.srv.close)

    def _assert_error_then_ping(
        self,
        malformed: bytes,
        code: int,
        ping_id: int = 90,
        timeout: float = 5.0,
    ) -> None:
        """Write a bad frame, assert the JSON-RPC error, then a later ping works."""
        self.srv.send_raw(malformed)
        err = self.srv.read_rpc(timeout=timeout)
        self.assertIn("error", err)
        self.assertEqual(err["error"]["code"], code)
        self.assertIsNone(err.get("id"))
        self.srv.assert_alive(self)
        self.srv.send_cl({"jsonrpc": "2.0", "id": ping_id, "method": "ping"})
        pong = self.srv.read_rpc(timeout=timeout)
        self.assertEqual(pong.get("id"), ping_id)
        self.assertIn("result", pong)
        self.srv.assert_alive(self)

    def test_invalid_json_then_later_request(self) -> None:
        self._assert_error_then_ping(b"{this is not json}\n", PARSE_ERROR, ping_id=91)

    def test_invalid_utf8_then_later_request(self) -> None:
        body = b"\xff\xfe"
        raw = f"Content-Length: {len(body)}\r\n\r\n".encode() + body
        self._assert_error_then_ping(raw, PARSE_ERROR, ping_id=92)

    def test_leading_newline_before_content_length_then_later_request(self) -> None:
        ping = {"jsonrpc": "2.0", "id": 3, "method": "ping"}
        raw = b"\n" + _rpc_bytes_content_length(ping)
        self._assert_error_then_ping(raw, PARSE_ERROR, ping_id=93)

    def test_negative_content_length_then_later_request(self) -> None:
        # Negative length cannot resync a binary stream: consume no body.
        raw = b"Content-Length: -5\r\n\r\n" + _rpc_bytes_content_length(
            {"jsonrpc": "2.0", "id": 94, "method": "ping"}
        )
        self.srv.send_raw(raw)
        err = self.srv.read_rpc()
        self.assertEqual(err["error"]["code"], PARSE_ERROR)
        self.assertIsNone(err.get("id"))
        pong = self.srv.read_rpc()
        self.assertEqual(pong.get("id"), 94)
        self.srv.assert_alive(self)

    def test_non_numeric_content_length_then_later_request(self) -> None:
        raw = b"Content-Length: nope\r\n\r\n" + _rpc_bytes_content_length(
            {"jsonrpc": "2.0", "id": 95, "method": "ping"}
        )
        self.srv.send_raw(raw)
        err = self.srv.read_rpc()
        self.assertEqual(err["error"]["code"], PARSE_ERROR)
        self.assertIsNone(err.get("id"))
        pong = self.srv.read_rpc()
        self.assertEqual(pong.get("id"), 95)
        self.srv.assert_alive(self)

    def test_jsonrpc_batch_then_later_request(self) -> None:
        # First byte '[' used to take the Content-Length path and hang forever.
        batch = b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n'
        self._assert_error_then_ping(
            batch, INVALID_REQUEST, ping_id=96, timeout=3.0
        )


class WaitSecTest(unittest.TestCase):
    """Item 3: wait_sec 0 polls; default 25; cap is real; NaN/negative become 0."""

    def setUp(self) -> None:
        server._JOBS.clear()
        self.addCleanup(server._JOBS.clear)
        self._orig_wait_max = server._WAIT_MAX_SEC
        self.addCleanup(setattr, server, "_WAIT_MAX_SEC", self._orig_wait_max)

    def _running_job(self, job_id: str = "running-job") -> str:
        with server._JOBS_LOCK:
            server._JOBS[job_id] = {"status": "running", "started": time.time()}
        return job_id

    def test_wait_sec_zero_returns_immediately(self) -> None:
        """``or 25`` used to turn a 0 poll into a 25s wait (then the cap)."""
        server._WAIT_MAX_SEC = 0.8
        job_id = self._running_job()
        t0 = time.time()
        out = server.handle_tool("get_review", {"job_id": job_id, "wait_sec": 0})
        elapsed = time.time() - t0
        self.assertEqual(out["status"], "running")
        self.assertLess(elapsed, 0.25)
        t0 = time.time()
        out = server.handle_tool("get_review", {"job_id": job_id, "wait_sec": 0.0})
        elapsed = time.time() - t0
        self.assertEqual(out["status"], "running")
        self.assertLess(elapsed, 0.25)

    def test_wait_is_capped_on_a_job_that_stays_running(self) -> None:
        """Cap must bite on a live poll, not just ``min(wait, 40)`` in isolation."""
        server._WAIT_MAX_SEC = 0.35
        job_id = self._running_job()
        t0 = time.time()
        out = server.handle_tool("get_review", {"job_id": job_id, "wait_sec": 25})
        elapsed = time.time() - t0
        self.assertEqual(out["status"], "running")
        self.assertGreaterEqual(elapsed, 0.30)
        self.assertLess(elapsed, 2.0)

    def test_negative_and_nan_wait_become_zero(self) -> None:
        server._WAIT_MAX_SEC = 0.8
        job_id = self._running_job()
        t0 = time.time()
        out = server.handle_tool("get_review", {"job_id": job_id, "wait_sec": -3})
        self.assertEqual(out["status"], "running")
        self.assertLess(time.time() - t0, 0.25)
        t0 = time.time()
        out = server.handle_tool(
            "get_review", {"job_id": job_id, "wait_sec": float("nan")}
        )
        self.assertEqual(out["status"], "running")
        self.assertLess(time.time() - t0, 0.25)
        self.assertTrue(math.isnan(float("nan")))

    def test_non_numeric_wait_sec_is_a_clean_tool_error(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            server.handle_tool(
                "get_review", {"job_id": "x", "wait_sec": "nope"}
            )
        self.assertIn("wait_sec", str(ctx.exception))


class JobIdTest(unittest.TestCase):
    """Item 4: job ids hash a length-prefixed (path, text), not path+NUL+text."""

    def setUp(self) -> None:
        self.original = voice_core.review_text
        self.addCleanup(setattr, voice_core, "review_text", self.original)
        # Agent note: job threads write receipts under server.ROOT. Keep them out of the real voice root.
        self._receipt_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._receipt_tmp.cleanup)
        original_root = server.ROOT
        server.ROOT = Path(self._receipt_tmp.name)
        self.addCleanup(setattr, server, "ROOT", original_root)
        server._JOBS.clear()
        self.addCleanup(server._JOBS.clear)
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(text, *, path="<stdin>", root=None, use_cache=True):  # noqa: ANN001
            release.wait(5)
            return {"violations": []}

        voice_core.review_text = slow

    def test_embedded_nul_pairs_do_not_collide_in_either_order(self) -> None:
        # Old encoding f"{path}\0{text}" collided for these two calls.
        a = server.start_review("bar\0baz", "foo")
        b = server.start_review("baz", "foo\0bar")
        self.assertNotEqual(a["job_id"], b["job_id"])
        # The other order of the same ambiguity.
        c = server.start_review("foo\0bar", "baz")
        d = server.start_review("bar", "baz\0foo")
        self.assertNotEqual(c["job_id"], d["job_id"])
        self.assertEqual(len({a["job_id"], b["job_id"], c["job_id"], d["job_id"]}), 4)


class JobTableEvictionTest(unittest.TestCase):
    """Item 5: finished jobs are bounded; running jobs are never dropped."""

    def setUp(self) -> None:
        self.original_review = voice_core.review_text
        self.addCleanup(setattr, voice_core, "review_text", self.original_review)
        # Agent note: job threads write receipts under server.ROOT. Keep them out of the real voice root.
        self._receipt_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._receipt_tmp.cleanup)
        original_root = server.ROOT
        server.ROOT = Path(self._receipt_tmp.name)
        self.addCleanup(setattr, server, "ROOT", original_root)
        self.original_max = server._FINISHED_MAX
        self.addCleanup(setattr, server, "_FINISHED_MAX", self.original_max)
        self.original_age = server._FINISHED_MAX_AGE_SEC
        self.addCleanup(setattr, server, "_FINISHED_MAX_AGE_SEC", self.original_age)
        self.original_time = server.time.time
        self.addCleanup(setattr, server.time, "time", self.original_time)
        server._JOBS.clear()
        self.addCleanup(server._JOBS.clear)
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def slow(text, *, path="<stdin>", root=None, use_cache=True):  # noqa: ANN001
            self.release.wait(5)
            return {"violations": []}

        voice_core.review_text = slow

    def test_drops_oldest_finished_beyond_cap_keeps_running(self) -> None:
        server._FINISHED_MAX = 2
        now = 1_700_000_000.0
        server.time.time = lambda: now
        with server._JOBS_LOCK:
            server._JOBS["old-a"] = {"status": "done", "finished": now - 30, "result": {}}
            server._JOBS["old-b"] = {"status": "done", "finished": now - 20, "result": {}}
            server._JOBS["old-c"] = {"status": "done", "finished": now - 10, "result": {}}
            server._JOBS["still-run"] = {"status": "running", "started": now - 1}
        created = server.start_review("fresh text", "p.md")
        with server._JOBS_LOCK:
            jobs = dict(server._JOBS)
        self.assertNotIn("old-a", jobs)
        self.assertIn("still-run", jobs)
        self.assertEqual(jobs["still-run"]["status"], "running")
        self.assertIn(created["job_id"], jobs)
        finished = [jid for jid, job in jobs.items() if job.get("status") != "running"]
        self.assertLessEqual(len(finished), 2)

    def test_drops_finished_jobs_older_than_one_hour(self) -> None:
        now = 1_700_000_000.0
        server.time.time = lambda: now
        with server._JOBS_LOCK:
            server._JOBS["ancient"] = {
                "status": "failed",
                "finished": now - 3600.1,
                "error": "old",
            }
            server._JOBS["fresh"] = {"status": "done", "finished": now - 10, "result": {}}
            server._JOBS["long-run"] = {"status": "running", "started": now - 7200}
        server.start_review("x", "p.md")
        with server._JOBS_LOCK:
            jobs = dict(server._JOBS)
        self.assertNotIn("ancient", jobs)
        self.assertIn("fresh", jobs)
        self.assertIn("long-run", jobs)
        self.assertEqual(jobs["long-run"]["status"], "running")


class ToolDescriptionTest(unittest.TestCase):
    """Item 6: get_review's advertised statuses match the handler."""

    def test_get_review_description_names_every_status(self) -> None:
        tool = next(t for t in server.TOOLS if t["name"] == "get_review")
        desc = tool["description"]
        for status in ("running", "done", "failed", "unknown"):
            self.assertIn(status, desc)
        # Payloads the handler actually returns today (partial results come later).
        self.assertIn("elapsed_sec", desc)
        self.assertIn("result", desc)
        self.assertIn("error", desc)


class MissingArgsAndUnknownToolTest(unittest.TestCase):
    """Item 7: missing arguments and unknown tools are isError; process stays up."""

    def setUp(self) -> None:
        self.srv = _ServerProc()
        self.addCleanup(self.srv.close)

    def test_unknown_tool_and_missing_args_are_tool_errors(self) -> None:
        self.srv.send_cl({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        init = self.srv.read_rpc()
        self.assertEqual(init["result"]["serverInfo"]["name"], "voice")
        self.srv.send_cl(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "not_a_tool", "arguments": {}},
            }
        )
        unknown = self.srv.read_rpc()
        self.assertTrue(unknown["result"]["isError"])
        self.srv.assert_alive(self)
        self.srv.send_cl(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_review", "arguments": {}},
            }
        )
        missing = self.srv.read_rpc()
        self.assertTrue(missing["result"]["isError"])
        self.srv.send_cl({"jsonrpc": "2.0", "id": 4, "method": "ping"})
        pong = self.srv.read_rpc()
        self.assertEqual(pong["id"], 4)
        self.assertIn("result", pong)
        self.srv.assert_alive(self)


class FramingStillWorksTest(unittest.TestCase):
    """Both inbound framings still round-trip a real initialize + ping."""

    def test_content_length_initialize_and_ping(self) -> None:
        srv = _ServerProc()
        self.addCleanup(srv.close)
        srv.send_cl({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        init = srv.read_rpc()
        self.assertEqual(init["result"]["serverInfo"]["name"], "voice")
        srv.send_cl({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(srv.read_rpc()["id"], 2)

    def test_ndjson_initialize_and_ping(self) -> None:
        srv = _ServerProc()
        self.addCleanup(srv.close)
        srv.send_ndjson({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        init = srv.read_rpc()
        self.assertEqual(init["result"]["serverInfo"]["name"], "voice")
        srv.send_ndjson({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(srv.read_rpc()["id"], 2)


if __name__ == "__main__":
    unittest.main()
