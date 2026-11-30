#!/usr/bin/env python3
"""Stop hook: a governed docs turn may not end without a completed voice review.

Agent note: docstack's plugin hook for Cursor's `stop` event. Stdlib only, so it
starts fast and needs no venv. The hook never runs a review itself. It checks
the transcript and the voice server's receipts, and if the check fails it asks
Cursor for one follow-up turn that tells the agent to run the review.

Contract:
- stdin: the Cursor stop payload (`conversation_id`, `status`, `loop_count`,
  `transcript_path`).
- stdout: `{}`, or `{"followup_message": "..."}`. Nothing else goes to stdout.
- Any internal error prints `{}` and logs to stderr. That is fail-open, the same
  default Cursor applies to crashing hooks.

What makes a turn governed (all three must hold):
1. The current unit (from the last real user prompt onward) carries an attached
   `Skill Name: docs-mode` or `Skill Name: technical-writing` block, or read one
   of those SKILL.md files.
2. The unit wrote a draft: an assistant text block, a `Write` body, or a
   `StrReplace` new string, of at least MIN_DRAFT_WORDS words. A clarifying
   question does not count.
3. The stop is `completed`, and `loop_count` is below MAX_GATE_LOOPS.

What the turn must show:
- The text of its LAST `start_review` call matches a receipt with status `done`,
  and that receipt's job id was polled by a `get_review` call in the same unit.

Why receipts: the transcript records tool inputs but not tool results. The
`done` status of a review is therefore only visible in the receipt files the
voice server writes to `<CURSOR_VOICE_ROOT>/.cache/review-receipts/`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Follow-up messages begin with this prefix. A follow-up never starts a new unit.
GATE_PREFIX = "Voice review gate:"
# A draft shorter than this is treated as a reply, not governed prose.
MIN_DRAFT_WORDS = 60
# Matches the hooks.json loop_limit. The script also stops at this count.
MAX_GATE_LOOPS = 2
# Name the voice MCP is registered under in the plugin's mcp.json.
VOICE_NAMESPACE = "plugin-docstack-voice"

# Attached skill blocks look like "Skill Name: docs-mode" in the user prompt.
SKILL_BLOCK = re.compile(r"Skill Name: (docs-mode|technical-writing)\b")
# Reads of the governed skill files count as well.
SKILL_PATH = re.compile(r"(docs-mode|technical-writing)/SKILL\.md$")
# Tools whose input carries the drafted prose, and the input field holding it.
DRAFT_FIELDS = {"Write": "contents", "StrReplace": "new_string"}


def emit(obj: dict[str, Any]) -> None:
    """Write the one JSON object Cursor reads from stdout."""
    print(json.dumps(obj))


def note(message: str) -> None:
    """Diagnostics go to stderr. Stdout is reserved for the hook response."""
    print(f"voice-turn-gate: {message}", file=sys.stderr)


def voice_root() -> Path:
    """Corpus home. Mirrors voice_core.VOICE_ROOT, which the server writes receipts under."""
    env = os.environ.get("CURSOR_VOICE_ROOT")
    return Path(env) if env else Path.home() / ".cursor" / "voice"


def receipt_dir(root: Path) -> Path:
    """Receipt location. Must match server.receipt_dir in voice/mcp/server.py."""
    return root / ".cache" / "review-receipts"


def load_transcript(path: Path) -> list[dict[str, Any]]:
    """Parse the JSONL transcript. A malformed line is skipped, not fatal."""
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def blocks(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The content blocks of one transcript entry, or an empty list."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict)]


def entry_text(entry: dict[str, Any]) -> str:
    """All text blocks of an entry, joined."""
    return "\n".join(
        str(b.get("text", "")) for b in blocks(entry) if b.get("type") == "text"
    )


def tool_uses(entry: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(name, input) for each tool_use block of an entry."""
    out: list[tuple[str, dict[str, Any]]] = []
    for block in blocks(entry):
        if block.get("type") == "tool_use":
            inp = block.get("input")
            out.append(
                (str(block.get("name", "")), inp if isinstance(inp, dict) else {})
            )
    return out


def current_unit(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries from the last real user prompt onward. Follow-ups stay in the unit."""
    for i in range(len(entries) - 1, -1, -1):
        entry = entries[i]
        if entry.get("role") != "user":
            continue
        if GATE_PREFIX in entry_text(entry)[:200]:
            continue
        return entries[i:]
    return []


def is_governed(unit: list[dict[str, Any]]) -> bool:
    """Condition 1: an attached governed skill, or a read of one of its SKILL.md files."""
    for entry in unit:
        if entry.get("role") == "user" and SKILL_BLOCK.search(entry_text(entry)):
            return True
        for name, inp in tool_uses(entry):
            if name == "Read" and SKILL_PATH.search(str(inp.get("path", ""))):
                return True
    return False


def word_count(text: str) -> int:
    return len(text.split())


def drafted(unit: list[dict[str, Any]]) -> bool:
    """Condition 2: the unit wrote at least MIN_DRAFT_WORDS words of prose."""
    for entry in unit:
        if entry.get("role") != "assistant":
            continue
        if word_count(entry_text(entry)) >= MIN_DRAFT_WORDS:
            return True
        for name, inp in tool_uses(entry):
            field = DRAFT_FIELDS.get(name)
            if field and word_count(str(inp.get(field, ""))) >= MIN_DRAFT_WORDS:
                return True
    return False


def voice_calls(unit: list[dict[str, Any]]) -> tuple[list[str], set[str]]:
    """Texts passed to start_review (in order), and job ids passed to get_review."""
    starts: list[str] = []
    polled: set[str] = set()
    for entry in unit:
        for name, inp in tool_uses(entry):
            if name != "CallDynamicTool" or inp.get("namespace") != VOICE_NAMESPACE:
                continue
            args = (
                inp.get("arguments") if isinstance(inp.get("arguments"), dict) else {}
            )
            tool = inp.get("toolName")
            if tool == "start_review":
                starts.append(str(args.get("text", "")))
            elif tool == "get_review":
                polled.add(str(args.get("job_id", "")))
    return starts, polled


def load_receipts(root: Path) -> list[dict[str, Any]]:
    """Every readable receipt. An unreadable file is skipped, not fatal."""
    directory = receipt_dir(root)
    if not directory.is_dir():
        return []
    receipts: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("job_id"):
            receipts.append(data)
    return receipts


def unfinished_reason(unit: list[dict[str, Any]], root: Path) -> str | None:
    """None when the final draft has a completed, polled review. Else the reason."""
    starts, polled = voice_calls(unit)
    if not starts:
        return "no start_review call was made for the final draft"
    text_sha = hashlib.sha256(starts[-1].encode("utf-8")).hexdigest()
    matching = [r for r in load_receipts(root) if r.get("text_sha256") == text_sha]
    for receipt in matching:
        if receipt.get("status") == "done" and str(receipt["job_id"]) in polled:
            return None
    failed = [r for r in matching if r.get("status") == "failed"]
    if failed:
        return f"the review failed: {failed[-1].get('reason', 'no reason recorded')}"
    if any(r.get("status") == "done" for r in matching):
        return "the review finished but get_review was not called for its job"
    return "the review has not finished, or get_review never returned done"


def followup(reason: str) -> str:
    """The message Cursor submits as the next user turn."""
    return (
        f"{GATE_PREFIX} this docs turn ends without a completed voice review of its "
        f"final draft ({reason}). Call start_review on plugin-docstack-voice with the "
        "final draft as text, then call get_review with its job_id until status is "
        "done. Fix each binding violation by rule_id as docs-mode voice-review.md "
        "says, run the check once more, and report what remains. If the review "
        "reports failed, say so and do not claim enforcement for the model-judged rules."
    )


def decide(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the hook response for one stop payload."""
    if payload.get("status") not in (None, "completed"):
        return {}
    loop_count = int(payload.get("loop_count") or 0)
    if loop_count >= MAX_GATE_LOOPS:
        note(f"loop cap {MAX_GATE_LOOPS} reached; the review was not verified")
        return {}
    transcript = payload.get("transcript_path")
    if not transcript:
        note("no transcript_path in payload; the turn cannot be scoped")
        return {}
    entries = load_transcript(Path(str(transcript)))
    unit = current_unit(entries)
    if not (is_governed(unit) and drafted(unit)):
        return {}
    reason = unfinished_reason(unit, voice_root())
    if reason is None:
        return {}
    return {"followup_message": followup(reason)}


def main() -> int:
    """Read the payload, decide, and print exactly one JSON object."""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("stop payload is not an object")
        emit(decide(payload))
    except Exception as exc:  # noqa: BLE001  fail open, like Cursor's default for hook crashes
        note(f"internal error, allowing the stop: {type(exc).__name__}: {exc}")
        emit({})
    return 0


if __name__ == "__main__":
    sys.exit(main())
