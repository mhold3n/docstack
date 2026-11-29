#!/usr/bin/env python3
"""Minimal stdio MCP server for dynamic voice corpus (voicectl wrappers).

Agent note: framing lives in ``stdio_rpc`` (NDJSON for Cursor + Content-Length
for acceptance). Never print diagnostics on stdout.

Corpus root is ``CURSOR_VOICE_ROOT`` (default ``~/.cursor/voice``), not the
plugin install path beside this file. Runtime code lives under the plugin;
user references/caches stay at VoiceRoot.
"""

from __future__ import annotations

import hashlib
import json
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
            "Wait up to wait_sec (default 25, max 40) for a start_review job. "
            "Returns {status: running, elapsed_sec} or {status: done, result}."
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
]


# Background review jobs, keyed by a hash of (path, text) so a repeated start is
# idempotent. In-memory only: a server restart forgets jobs, and get_review then
# reports an unknown job_id instead of guessing.
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_WAIT_MAX_SEC = 40.0


def _run_job(job_id: str, text: str, path: str) -> None:
    """Thread body: run the full review and store the result or the error."""
    try:
        outcome: dict[str, Any] = {
            "status": "done",
            "result": voice_core.review_text(text, path=path, root=ROOT),
        }
    except Exception as exc:  # noqa: BLE001  stored, then surfaced by get_review
        outcome = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    with _JOBS_LOCK:
        _JOBS[job_id].update(outcome)
        _JOBS[job_id]["finished"] = time.time()


def start_review(text: str, path: str) -> dict[str, Any]:
    """Create the job for (path, text) unless one already exists."""
    job_id = hashlib.sha256(f"{path}\0{text}".encode()).hexdigest()[:16]
    with _JOBS_LOCK:
        existing = _JOBS.get(job_id)
        # Reuse only a job still running. A finished job may predate an edit to
        # the skill or corpus. review_text's own cache makes a rerun instant when
        # its inputs are unchanged.
        if existing and existing["status"] == "running":
            return {"job_id": job_id, "status": "running", "reused": True}
        _JOBS[job_id] = {"status": "running", "started": time.time()}
    threading.Thread(
        target=_run_job, args=(job_id, text, path), daemon=True, name=f"review-{job_id}"
    ).start()
    return {"job_id": job_id, "status": "running", "reused": False}


def get_review(job_id: str, wait_sec: float) -> dict[str, Any]:
    """Poll a job for up to ``wait_sec`` seconds (capped below the MCP limit)."""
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


def handle_tool(name: str, args: dict) -> Any:
    if name == "get_voice_profile":
        return voice_core.ensure_profile(ROOT)
    if name == "ensure_voice_corpus":
        p = voice_core.ensure_profile(ROOT)
        return {"corpus_version": p.get("corpus_version"), "empty": p.get("empty")}
    if name == "check_zone":
        return voice_core.check_zone(
            args["text"], path=args.get("path") or "<stdin>", root=ROOT
        )
    if name == "start_review":
        return start_review(args["text"], args.get("path") or "<stdin>")
    if name == "get_review":
        return get_review(str(args["job_id"]), float(args.get("wait_sec") or 25))
    if name == "review_file":
        return voice_core.review_file(Path(args["path"]), ROOT)
    if name == "review_text":
        return voice_core.review_text(
            args["text"], path=args.get("path") or "<stdin>", root=ROOT
        )
    raise ValueError(f"unknown tool {name}")


def main() -> None:
    while True:
        msg = stdio_rpc.read_message()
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
