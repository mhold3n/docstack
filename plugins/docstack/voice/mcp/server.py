#!/usr/bin/env python3
"""Minimal stdio MCP server for dynamic voice corpus (voicectl wrappers).

Agent note: framing lives in ``stdio_rpc`` (NDJSON for Cursor + Content-Length
for acceptance). Never print diagnostics on stdout. ``main`` catches
``stdio_rpc.FrameError`` so a bad frame becomes a JSON-RPC error and the
process keeps serving; it must not exit on parse failure.

Corpus root is ``CURSOR_VOICE_ROOT`` (default ``~/.cursor/voice``), not the
plugin install path beside this file. Runtime code lives under the plugin;
user references/caches stay at VoiceRoot.

Job ids hash a length-prefixed (path, text). Finished jobs are evicted when a
new job is created (keep every running job; at most 32 finished; drop finished
jobs older than one hour). ``wait_sec`` of 0 is a non-blocking poll; missing
``wait_sec`` still defaults to 25 and the wait is capped at ``_WAIT_MAX_SEC``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Agent note: VoiceRuntime = parents[1] (…/voice). Corpus = voice_core.VOICE_ROOT.
VOICE_RUNTIME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VOICE_RUNTIME / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stdio_rpc  # noqa: E402
import voice_core  # noqa: E402

# Env-backed corpus home. Never Path(__file__).parents[1] after the plugin move.
ROOT = voice_core.VOICE_ROOT

TOOLS = [
    {
        "name": "get_voice_profile",
        "description": "Return the current cached voice profile (ensures freshness).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ensure_voice_corpus",
        "description": "Rebuild voice profile if the reference corpus changed.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_zone",
        "description": (
            "Instant, no model: measure text against the forensic zone of the "
            "reference reports (sentence-length mix, hedges, contrast, "
            "restrictions, demonstratives, chat artifacts). Returns rule-tagged "
            "violations. Safe to call on every draft."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "path": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "start_review",
        "description": (
            "Start the full review (technical-writing rules, forensic zone, voice "
            "profile) in the background and return a job_id at once. The model "
            "call takes minutes, longer than one MCP request may last. Then call "
            "get_review until status is not running. Starting the same text again "
            "returns the same job."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "path": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "get_review",
        "description": (
            "Wait up to wait_sec seconds (default 25, max 40; 0 polls without "
            "blocking) for a start_review job. Returns one of four statuses: "
            "running ({job_id, elapsed_sec}), done ({job_id, result}), "
            "failed ({job_id, error}), or unknown ({error})."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "wait_sec": {"type": "number"},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "review_file",
        "description": (
            "Synchronous. Review a prose file against the voice profile. Takes "
            "minutes and can exceed the MCP request limit. Inside a writing turn "
            "use start_review and get_review instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "review_text",
        "description": (
            "Synchronous. Review raw text against the technical-writing rules, "
            "forensic zone, and voice profile. Takes minutes and can exceed the "
            "MCP request limit. Inside a writing turn use start_review and "
            "get_review instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "seed_variants",
        "description": (
            "Opt-in only. Replace a budgeted number of standard spellings with the "
            "writer's recorded variants from the provenance ledger tables and return "
            "variation_log. Pass opt_in true only for a deliverable the user marked "
            "for voice-matched variation. Returns the text unchanged with "
            "ledger_variants unavailable when no table exists. Budget is zero for "
            "short text. Revert with the log."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "path": {"type": "string"},
                "opt_in": {"type": "boolean"},
            },
            "required": ["text", "opt_in"],
        },
    },
]


# Background review jobs, keyed by a hash of (path, text) so a repeated start is
# idempotent. In-memory only: a server restart forgets jobs, and get_review then
# reports an unknown job_id instead of guessing.
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_WAIT_MAX_SEC = 40.0
# Finished-job table: running jobs are never dropped. Tests monkeypatch these.
_FINISHED_MAX = 32
_FINISHED_MAX_AGE_SEC = 3600.0


def _encode_job_key(path: str, text: str) -> bytes:
    """Length-prefixed (path, text). An embedded NUL cannot collide two pairs.

    The old ``f"{path}\\0{text}"`` encoding made
    ``start_review("bar\\0baz", "foo")`` and ``start_review("baz", "foo\\0bar")``
    the same job.
    """
    path_b = path.encode("utf-8")
    text_b = text.encode("utf-8")
    return (
        len(path_b).to_bytes(8, "big")
        + path_b
        + len(text_b).to_bytes(8, "big")
        + text_b
    )


def _job_id_for(path: str, text: str) -> str:
    """Stable 16-hex id for one (path, text) pair."""
    return hashlib.sha256(_encode_job_key(path, text)).hexdigest()[:16]


def _evict_finished_locked(now: float) -> None:
    """Drop finished jobs older than 1 hour, then keep at most 32 finished.

    Caller must hold ``_JOBS_LOCK``. Running jobs are never evicted. Called
    whenever a job is created, not when a running job is reused.
    """
    drop: list[str] = []
    finished: list[tuple[float, str]] = []
    for jid, job in _JOBS.items():
        if job.get("status") == "running":
            continue
        finished_at = float(job.get("finished") or job.get("started") or 0.0)
        if now - finished_at > _FINISHED_MAX_AGE_SEC:
            drop.append(jid)
        else:
            finished.append((finished_at, jid))
    for jid in drop:
        del _JOBS[jid]
    if len(finished) > _FINISHED_MAX:
        finished.sort()
        for _, jid in finished[: len(finished) - _FINISHED_MAX]:
            del _JOBS[jid]


def _run_job(job_id: str, text: str, path: str, root: Path | None = None) -> None:
    """Thread body: run the full review and store the result or the error.

    If the job was cleared from the table (tests, or a future restart of this
    row) the result is dropped rather than crashing the thread. ``root`` is bound
    when the job starts, so a receipt always lands in the root that was current
    then, even if the global ``ROOT`` changes while the job runs.
    """
    root = root or ROOT
    try:
        outcome: dict[str, Any] = {
            "status": "done",
            "result": voice_core.review_text(text, path=path, root=root),
        }
    except Exception as exc:  # noqa: BLE001  stored, then surfaced by get_review
        outcome = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    # Agent note: the receipt is written before the table lookup so the turn gate
    # can verify a finished review even after this process evicts the job.
    _write_receipt(job_id, text, path, outcome, root)
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job.update(outcome)
        job["finished"] = time.time()


def _write_receipt(
    job_id: str, text: str, path: str, outcome: dict[str, Any], root: Path
) -> None:
    """Persist a small receipt for one finished job under ``.cache/review-receipts``.

    Agent note: the receipt holds status, the SHA-256 of the reviewed text, and
    the job id. It never holds the review result. The stop hook
    (``plugins/docstack/hooks/voice-turn-gate.py``) reads these files to check
    that the last draft of a governed turn was reviewed to ``done``. A status of
    ``done`` whose result carries an ``error`` key is recorded as ``failed``.
    Write errors go to stderr only, because stdout carries the JSON-RPC stream.
    """
    result = outcome.get("result") if isinstance(outcome.get("result"), dict) else {}
    status = str(outcome["status"])
    reason = outcome.get("error")
    if status == "done" and result.get("error"):
        status = "failed"
        reason = str(result["error"])
    receipt: dict[str, Any] = {
        "job_id": job_id,
        "status": status,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "path": path,
        "finished_at": time.time(),
    }
    if reason:
        receipt["reason"] = str(reason)
    target = receipt_dir(root) / f"{job_id}.json"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(receipt), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        print(f"review receipt not written for {job_id}: {exc}", file=sys.stderr)


def receipt_dir(root: Path) -> Path:
    """Directory holding review receipts. The stop hook computes the same path."""
    return root / ".cache" / "review-receipts"


def start_review(text: str, path: str) -> dict[str, Any]:
    """Create the job for (path, text) unless one already exists."""
    job_id = _job_id_for(path, text)
    with _JOBS_LOCK:
        existing = _JOBS.get(job_id)
        # Reuse only a job still running. A finished job may predate an edit to
        # the skill or corpus. review_text's own cache makes a rerun instant when
        # its inputs are unchanged.
        if existing and existing["status"] == "running":
            return {"job_id": job_id, "status": "running", "reused": True}
        _evict_finished_locked(time.time())
        _JOBS[job_id] = {"status": "running", "started": time.time()}
    threading.Thread(
        target=_run_job,
        args=(job_id, text, path, ROOT),
        daemon=True,
        name=f"review-{job_id}",
    ).start()
    return {"job_id": job_id, "status": "running", "reused": False}


def get_review(job_id: str, wait_sec: float) -> dict[str, Any]:
    """Poll a job for up to ``wait_sec`` seconds (capped below the MCP limit).

    ``wait_sec`` 0 (or 0.0) returns on the first check: running, done, failed,
    or unknown. The 0.5s sleep only runs when the deadline is still in the
    future, so a poll does not wait half a second.
    """
    deadline = time.time() + max(0.0, min(wait_sec, _WAIT_MAX_SEC))
    while True:
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return {"status": "unknown", "error": f"no job {job_id}; start_review again"}
            if job["status"] != "running":
                return {"job_id": job_id, **{k: v for k, v in job.items() if k != "started"}}
            elapsed = time.time() - job["started"]
        if time.time() >= deadline:
            return {"job_id": job_id, "status": "running", "elapsed_sec": round(elapsed, 1)}
        time.sleep(0.5)


def _wait_sec_from_args(args: dict) -> float:
    """Parse get_review's wait_sec. Missing → 25; 0 is a poll; NaN/negative → 0.

    Agent note: do not use ``args.get("wait_sec") or 25``. 0 and 0.0 are valid
    non-blocking polls and must not be replaced by the default. Non-numeric
    values raise ValueError so the MCP layer can return an isError tool result.
    """
    raw = args.get("wait_sec")
    if raw is None:
        return 25.0
    try:
        wait_sec = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("wait_sec must be a number") from exc
    if math.isnan(wait_sec) or wait_sec < 0:
        return 0.0
    return wait_sec


def handle_tool(name: str, args: dict) -> Any:
    """Dispatch one tools/call. Unknown names and bad args raise for isError."""
    if name == "get_voice_profile":
        return voice_core.ensure_profile(ROOT)
    if name == "ensure_voice_corpus":
        p = voice_core.ensure_profile(ROOT)
        return {"corpus_version": p.get("corpus_version"), "empty": p.get("empty")}
    if name == "seed_variants":
        return voice_core.seed_variants(
            args["text"],
            path=args.get("path") or "<stdin>",
            opt_in=args["opt_in"],
            root=ROOT,
        )
    if name == "check_zone":
        return voice_core.check_zone(
            args["text"], path=args.get("path") or "<stdin>", root=ROOT
        )
    if name == "start_review":
        return start_review(args["text"], args.get("path") or "<stdin>")
    if name == "get_review":
        return get_review(str(args["job_id"]), _wait_sec_from_args(args))
    if name == "review_file":
        return voice_core.review_file(Path(args["path"]), ROOT)
    if name == "review_text":
        return voice_core.review_text(
            args["text"], path=args.get("path") or "<stdin>", root=ROOT
        )
    raise ValueError(f"unknown tool {name}")


def main() -> None:
    """Serve JSON-RPC over stdin until EOF. Bad frames get an error, then continue."""
    while True:
        try:
            msg = stdio_rpc.read_message()
        except stdio_rpc.FrameError as exc:
            stdio_rpc.write_message(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": exc.code, "message": exc.message},
                }
            )
            continue
        if msg is None:
            break
        mid = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            # Echo client's protocolVersion when present so Cursor's 2025-11-25
            # handshake matches; fall back to the classic MCP date.
            params = msg.get("params") or {}
            protocol = params.get("protocolVersion") or "2024-11-05"
            stdio_rpc.write_message(
                {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "protocolVersion": protocol,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "voice", "version": "1.0.0"},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            stdio_rpc.write_message(
                {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
            )
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                result = handle_tool(name, args)
                stdio_rpc.write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "content": [
                                {"type": "text", "text": json.dumps(result, indent=2)}
                            ]
                        },
                    }
                )
            except Exception as exc:
                stdio_rpc.write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "isError": True,
                            "content": [{"type": "text", "text": str(exc)}],
                        },
                    }
                )
        elif method == "ping":
            stdio_rpc.write_message({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            if mid is not None:
                stdio_rpc.write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": mid,
                        "error": {"code": -32601, "message": f"unknown {method}"},
                    }
                )


if __name__ == "__main__":
    main()
