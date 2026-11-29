"""Load the technical-writing rules straight from the skill document.

Agent note (intent). The voice reviewer must judge text by the same rules the
drafting agent was given, and those rules must have one home. That home is
``skills/technical-writing/SKILL.md``. This module reads it at review time and
returns the rule text verbatim plus a version hash. Nothing is copied into the
voice runtime, so an edit to the skill changes the next review and invalidates
cached ones (the hash goes into the review cache key).

What is extracted. Everything from the ``## Argument shape`` heading up to the
``## Demonstrations`` heading. That span holds R1 to R18, the guards G1 to G5,
and the "Unslop: what still applies" section, which is the precedence between
the skill and ``unslop``. Rule ids come from ``### R<n>.`` and ``### G<n>.``
headings.

Where the skill lives. The plugin installs ``voice/`` and ``skills/`` as
siblings, so the path is ``<voice>/../skills/technical-writing/SKILL.md``.
``DOCSTACK_TECH_WRITING_SKILL`` overrides it. A missing or malformed skill
raises ``SkillRulesError``. There is no built-in copy to fall back on, because a
silent fallback is a second authority.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

START_HEADING = "## Argument shape"
END_HEADING = "## Demonstrations"
_RULE_HEADING = re.compile(r"^###\s+([RG]\d+)\.\s+(.+?)\s*$", re.MULTILINE)


class SkillRulesError(RuntimeError):
    """The technical-writing skill is missing or its rule section is unreadable."""


@dataclass(frozen=True)
class SkillRules:
    """Rule text plus the ids a reviewer may cite."""

    path: str
    version: str  # sha256 of the extracted span, first 16 hex chars
    ids: tuple[str, ...]  # in document order, for example ("R1", ..., "G5")
    titles: dict[str, str]
    text: str  # verbatim span, including the unslop precedence section


def default_skill_path() -> Path:
    """Return the skill path, honoring the environment override."""
    override = os.environ.get("DOCSTACK_TECH_WRITING_SKILL")
    if override:
        return Path(override)
    # lib/ -> voice/ -> plugin root. resolve() follows the runtime symlink.
    plugin_root = Path(__file__).resolve().parents[2]
    return plugin_root / "skills" / "technical-writing" / "SKILL.md"


def load_rules(path: Path | None = None) -> SkillRules:
    """Read and parse the rule section. Raises SkillRulesError on any problem."""
    path = path or default_skill_path()
    try:
        body = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkillRulesError(f"cannot read technical-writing skill at {path}: {exc}") from exc
    start = body.find(START_HEADING)
    end = body.find(END_HEADING)
    if start < 0 or end < 0 or end <= start:
        raise SkillRulesError(
            f"{path} must contain {START_HEADING!r} before {END_HEADING!r}"
        )
    span = body[start:end].strip()
    found = _RULE_HEADING.findall(span)
    ids = tuple(rid for rid, _ in found)
    if len(set(ids)) != len(ids) or not ids:
        raise SkillRulesError(f"{path} has missing or duplicate rule ids: {ids}")
    return SkillRules(
        path=str(path),
        version=hashlib.sha256(span.encode("utf-8")).hexdigest()[:16],
        ids=ids,
        titles={rid: title for rid, title in found},
        text=span,
    )
