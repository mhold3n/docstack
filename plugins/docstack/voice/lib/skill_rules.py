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
headings. The ``## Review subjects`` table lives outside that span and is parsed
separately for per-subject fan-out.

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
SUBJECTS_HEADING = "## Review subjects"
_RULE_HEADING = re.compile(r"^###\s+([RG]\d+)\.\s+(.+?)\s*$", re.MULTILINE)
_SUBJECT_ROW = re.compile(
    r"^\|\s*([a-z_][a-z0-9_]*)\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\s*\|\s*$",
    re.MULTILINE,
)
_RULE_ID_TOKEN = re.compile(r"[RG]\d+")


class SkillRulesError(RuntimeError):
    """The technical-writing skill is missing or its rule section is unreadable."""


@dataclass(frozen=True)
class Subject:
    """One review fan-out subject from the skill's Review subjects table."""

    name: str
    rule_ids: tuple[str, ...]
    profile_fields: tuple[str, ...]
    tiers: str


@dataclass(frozen=True)
class SkillRules:
    """Rule text plus the ids a reviewer may cite."""

    path: str
    version: str  # sha256 of the extracted span, first 16 hex chars
    ids: tuple[str, ...]  # in document order, for example ("R1", ..., "G5")
    titles: dict[str, str]
    text: str  # verbatim span, including the unslop precedence section
    subjects: tuple[Subject, ...]

    def text_for(self, subject_name: str) -> str:
        """Return verbatim rule sections for one subject's rule ids, in id order."""
        subject = _subject_by_name(self.subjects, subject_name)
        parts: list[str] = []
        for rid in subject.rule_ids:
            block = _rule_block(self.text, rid)
            if block is None:
                raise SkillRulesError(f"rule {rid!r} has no section in {self.path}")
            parts.append(block)
        return "\n\n".join(parts).strip()

    def subject_version(self, subject_name: str) -> str:
        """Hash of this subject's rule text plus its table row (for cache keys)."""
        subject = _subject_by_name(self.subjects, subject_name)
        row = "|".join(
            (
                subject.name,
                ",".join(subject.rule_ids),
                ",".join(subject.profile_fields),
                subject.tiers,
            )
        )
        payload = f"{self.text_for(subject_name)}\n{row}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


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
    titles = {rid: title for rid, title in found}
    subjects = _parse_subjects(body, path, ids)
    _validate_subject_coverage(subjects, ids, path)
    return SkillRules(
        path=str(path),
        version=hashlib.sha256(span.encode("utf-8")).hexdigest()[:16],
        ids=ids,
        titles=titles,
        text=span,
        subjects=subjects,
    )


def _subject_by_name(subjects: tuple[Subject, ...], name: str) -> Subject:
    for subject in subjects:
        if subject.name == name:
            return subject
    raise SkillRulesError(f"unknown review subject {name!r}")


def _rule_block(span: str, rule_id: str) -> str | None:
    """Extract one ### rule section from the rules span."""
    pattern = re.compile(
        rf"(^###\s+{re.escape(rule_id)}\.\s+.+?)(?=^###\s+[RG]\d+\.|^##\s|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(span)
    if not match:
        return None
    return match.group(1).strip()


def _parse_subjects(body: str, path: Path, known_ids: tuple[str, ...]) -> tuple[Subject, ...]:
    """Parse the Review subjects markdown table after SUBJECTS_HEADING."""
    idx = body.find(SUBJECTS_HEADING)
    if idx < 0:
        raise SkillRulesError(f"{path} must contain {SUBJECTS_HEADING!r}")
    section = body[idx : idx + 8000]
    # Stop at the next ## heading that is not part of the table.
    next_h2 = section.find("\n## ", len(SUBJECTS_HEADING))
    if next_h2 > 0:
        section = section[:next_h2]
    rows = _SUBJECT_ROW.findall(section)
    if not rows:
        raise SkillRulesError(f"{path} has a malformed {SUBJECTS_HEADING} table")
    known = set(known_ids)
    subjects: list[Subject] = []
    seen_names: set[str] = set()
    for name, rules_cell, fields_cell, tiers_cell in rows:
        if not _RULE_ID_TOKEN.search(rules_cell):
            continue
        if name in seen_names:
            raise SkillRulesError(f"{path} repeats review subject {name!r}")
        seen_names.add(name)
        rule_ids = tuple(_RULE_ID_TOKEN.findall(rules_cell.replace(" ", "")))
        if not rule_ids:
            raise SkillRulesError(f"{path} subject {name!r} lists no rule ids")
        for rid in rule_ids:
            if rid not in known:
                raise SkillRulesError(f"{path} subject {name!r} lists unknown id {rid!r}")
        profile_fields = tuple(
            f.strip() for f in fields_cell.split(",") if f.strip()
        )
        tiers = tiers_cell.strip()
        if tiers not in ("all", "report"):
            raise SkillRulesError(f"{path} subject {name!r} has invalid tiers {tiers!r}")
        subjects.append(
            Subject(
                name=name,
                rule_ids=rule_ids,
                profile_fields=profile_fields,
                tiers=tiers,
            )
        )
    return tuple(subjects)


def _validate_subject_coverage(
    subjects: tuple[Subject, ...], ids: tuple[str, ...], path: Path
) -> None:
    """Every R/G id must appear in exactly one subject."""
    assigned: dict[str, str] = {}
    for subject in subjects:
        for rid in subject.rule_ids:
            if rid in assigned:
                raise SkillRulesError(
                    f"{path} assigns {rid!r} to both {assigned[rid]!r} and {subject.name!r}"
                )
            assigned[rid] = subject.name
    missing = [rid for rid in ids if rid not in assigned]
    if missing:
        raise SkillRulesError(f"{path} has rule ids in no subject: {missing}")
    extra = [rid for rid in assigned if rid not in ids]
    if extra:
        raise SkillRulesError(f"{path} lists nonexistent rule ids in subjects: {extra}")