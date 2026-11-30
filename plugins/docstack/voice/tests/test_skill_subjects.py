"""Regression tests for review subjects in skill_rules and doc consistency.

Agent note. Run from ``plugins/docstack`` with
``CURSOR_VOICE_ROOT=<sandbox> …/python -m unittest voice/tests/test_skill_subjects.py``.
Failing-first cases use fixture copies of the skill so the installed skill stays canonical.
"""

from __future__ import annotations

import ast
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
MCP = Path(__file__).resolve().parents[1] / "mcp"
SKILLS = Path(__file__).resolve().parents[2] / "skills"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(MCP))

import server  # noqa: E402
import skill_rules  # noqa: E402

SKILL = SKILLS / "technical-writing" / "SKILL.md"
DOCS_MODE = SKILLS / "docs-mode" / "SKILL.md"
VOICE_REVIEW = SKILLS / "docs-mode" / "voice-review.md"

# Agent note: the trigger and tier rules are checked by their sentences. Marker
# labels must never appear in shipped skill prose.
LEAKED_MARKERS = ("VOICE_REVIEW_TRIGGER", "RFC_SCOPE_TIER")
RFC_LINE = "RFCs that carry an argument belong in the middle scope tier (R1 through R9 and G1 through G5)."
TRIGGER_RULE = (
    "When prose is governed by technical-writing (reports, method justifications, "
    "analysis write-ups, RFCs and READMEs, doc pages, or PR descriptions that carry "
    "an argument, and a drafted passage a user asks for even if returned in chat) "
    "the voice review runs. Ordinary conversational replies, status messages, "
    "commit messages, API reference, and UI strings do not invoke technical-writing "
    "and get no review."
)
_RULE_ID = re.compile(r"[RG]\d+")


def _tools_from_server() -> set[str]:
    """Parse TOOLS names from server.py without executing MCP."""
    src = (MCP / "server.py").read_text(encoding="utf-8")
    mod = ast.parse(src)
    for node in mod.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOLS":
                    return {elt["name"] for elt in ast.literal_eval(node.value) if "name" in elt}
    raise AssertionError("TOOLS not found in server.py")


class SkillSubjectsLoadTest(unittest.TestCase):
    def test_real_skill_covers_every_rule_once(self) -> None:
        rules = skill_rules.load_rules(SKILL)
        covered: list[str] = []
        for subject in rules.subjects:
            covered.extend(subject.rule_ids)
        self.assertEqual(sorted(covered), sorted(rules.ids))
        self.assertEqual(len(covered), len(set(covered)))

    def test_text_for_returns_only_that_subjects_sections(self) -> None:
        rules = skill_rules.load_rules(SKILL)
        block = rules.text_for("argument_shape")
        for rid in ("R1", "R2", "R6", "R8"):
            self.assertIn(f"### {rid}.", block)
        self.assertNotIn("### R3.", block)
        self.assertNotIn("### G1.", block)

    def test_subject_version_isolated_to_subject_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "SKILL.md"
            shutil.copy(SKILL, copy)
            before = skill_rules.load_rules(copy)
            versions = {s.name: before.subject_version(s.name) for s in before.subjects}
            text = copy.read_text(encoding="utf-8")
            copy.write_text(text.replace("### R4. Let epistemic", "### R4. (edit) Let epistemic"))
            after = skill_rules.load_rules(copy)
            self.assertNotEqual(versions["stance_contrast"], after.subject_version("stance_contrast"))
            self.assertEqual(
                versions["argument_shape"], after.subject_version("argument_shape")
            )


class SkillSubjectsValidationTest(unittest.TestCase):
    def _copy(self) -> tuple[Path, Path]:
        tmp = tempfile.mkdtemp()
        copy = Path(tmp) / "SKILL.md"
        shutil.copy(SKILL, copy)
        return Path(tmp), copy

    def test_missing_subjects_section(self) -> None:
        tmp, copy = self._copy()
        try:
            copy.write_text(
                copy.read_text().replace(skill_rules.SUBJECTS_HEADING, "## No subjects here")
            )
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(copy)
        finally:
            shutil.rmtree(tmp)

    def test_rule_in_two_subjects(self) -> None:
        tmp, copy = self._copy()
        try:
            copy.write_text(
                copy.read_text().replace(
                    "| argument_shape | R1, R2, R6, R8 |",
                    "| argument_shape | R1, R2, R3, R6, R8 |",
                )
            )
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(copy)
        finally:
            shutil.rmtree(tmp)

    def test_rule_in_no_subject(self) -> None:
        tmp, copy = self._copy()
        try:
            copy.write_text(
                copy.read_text().replace(
                    "| stance_contrast | R4, R5 |",
                    "| stance_contrast | R4 |",
                )
            )
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(copy)
        finally:
            shutil.rmtree(tmp)

    def test_unknown_rule_id_in_table(self) -> None:
        tmp, copy = self._copy()
        try:
            copy.write_text(
                copy.read_text().replace(
                    "| stance_contrast | R4, R5 |",
                    "| stance_contrast | R4, R5, R99 |",
                )
            )
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(copy)
        finally:
            shutil.rmtree(tmp)

    def test_duplicate_subject_name(self) -> None:
        tmp, copy = self._copy()
        try:
            body = copy.read_text()
            row = "| argument_shape | R1, R2, R6, R8 | rhetoric, hedging, sentence_construction | all |"
            copy.write_text(body.replace(row, row + "\n" + row))
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(copy)
        finally:
            shutil.rmtree(tmp)

    def test_unknown_subject_name_for_text_for(self) -> None:
        rules = skill_rules.load_rules(SKILL)
        with self.assertRaises(skill_rules.SkillRulesError):
            rules.text_for("not_a_subject")


class DocConsistencyTest(unittest.TestCase):
    def test_chat_prose_trigger_identical_across_three_docs(self) -> None:
        for path in (SKILL, DOCS_MODE, VOICE_REVIEW):
            body = path.read_text(encoding="utf-8")
            for marker in LEAKED_MARKERS:
                self.assertNotIn(marker, body, msg=str(path))
            self.assertIn("The trigger is the skill, not the channel.", body, msg=str(path))
            self.assertIn(TRIGGER_RULE, body, msg=str(path))

    def test_rfc_tier_sentence_in_all_three(self) -> None:
        for path in (SKILL, DOCS_MODE, VOICE_REVIEW):
            body = path.read_text(encoding="utf-8")
            self.assertIn(RFC_LINE, body, msg=str(path))

    def test_voice_review_lists_server_tools(self) -> None:
        exposed = _tools_from_server()
        body = VOICE_REVIEW.read_text(encoding="utf-8")
        for name in exposed:
            self.assertIn(f"`{name}`", body, msg=f"missing tool {name}")

    def test_voice_review_lists_get_review_statuses(self) -> None:
        body = VOICE_REVIEW.read_text(encoding="utf-8")
        for status in ("running", "done", "failed", "unknown"):
            self.assertIn(f"`{status}`", body, msg=f"missing status {status}")

    def test_every_mentioned_rule_id_exists_in_skill(self) -> None:
        rules = skill_rules.load_rules(SKILL)
        known = set(rules.ids)
        for path in (SKILL, DOCS_MODE, VOICE_REVIEW):
            for rid in set(_RULE_ID.findall(path.read_text(encoding="utf-8"))):
                self.assertIn(rid, known, msg=f"{rid} in {path} not in skill rule headings")


if __name__ == "__main__":
    unittest.main()