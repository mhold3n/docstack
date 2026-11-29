"""Regression tests for review_text / check_zone after zone v5 and review-logic 3.

Agent note. Run from ``plugins/docstack`` with
``CURSOR_VOICE_ROOT=/tmp/swarm-f-core-root …/python -m unittest voice/tests/test_review_core.py``.
Provider is mock, or ``voice_core._live_json`` is replaced. No network.

What is asserted, by intent:
  * A non-object in the model's ``violations`` list is skipped, recorded in
    ``rejected_violations``, and must not drop the valid findings. A non-list
    ``violations`` value is one error-free rejection. Non-dict
    ``suppressed_voice_notes`` items are dropped, not crashed on.
  * Over-budget text still returns the zone result plus the promised error
    string, and is never cut. A zone ValueError returns the error only.
  * ``check_passage`` is called with ``root`` as str so ledger variants resolve.
  * ``build_review_system`` tells the model which metrics are measured outside
    (the call's ``flaggable_metrics``) and to judge R3–R6 qualitatively when
    their metrics are not flaggable. Weak-resolution notes (value + range) go
    into the system prompt.
  * ``REVIEW_LOGIC_VERSION`` is ``3``. Changing ``forensics.FORENSICS_VERSION``
    or ``rules.version`` changes the review cache key.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import forensics  # noqa: E402
import skill_rules  # noqa: E402
import voice_core  # noqa: E402

SKILL = LIB.parents[1] / "skills" / "technical-writing" / "SKILL.md"

REF_A = (
    "# Report A\n\n## Introduction\n\n"
    + " ".join(
        "The study selected the method because it refines the estimate, although it "
        "requires evenly spaced samples, which poses no issue here as the engineer "
        "sets the step. The value was computed. Eqn. 3 gives the result, and a finer "
        "step could change the last digit."
        for _ in range(14)
    )
    + "\n"
)
REF_B = (
    "## Overview\n\n"
    + " ".join(
        "The researchers will compare the models under a shared excitation, and the "
        "comparison may suggest which law transmits less force, rather than which one "
        "is cheaper to build, while the other limit stays open for later work. "
        "This is not yet established."
        for _ in range(14)
    )
    + "\n"
)

G1_TEXT = "I think this is wrong. Does it hold?"


def _write_corpus(tmp: Path, *, provenance: bool = False) -> None:
    """Two synthetic refs, mock provider, banks off. Optional variant ledger."""
    active = tmp / "references" / "active"
    active.mkdir(parents=True, exist_ok=True)
    (active / "a.md").write_text(REF_A)
    (active / "b.md").write_text(REF_B)
    (tmp / "config.yaml").write_text(
        "enabled: true\nprovider: mock\nbanks:\n  enabled: false\n"
    )
    if provenance:
        prov = tmp / "provenance"
        prov.mkdir(exist_ok=True)
        (prov / "x.ledger.md").write_text(
            "## Recorded orthographic variants\n\n"
            "| variant | standard | reference |\n"
            "| --- | --- | --- |\n"
            "| teh | the | a.md |\n"
        )


class _Span:
    def update(self, **_kw: object) -> None:
        return None


@contextlib.contextmanager
def _no_trace(**_kw: object):  # noqa: ANN202
    yield _Span()


class ReviewCoreTestCase(unittest.TestCase):
    """Temp corpus + skill override shared by review_text tests."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="voice-review-core-"))
        _write_corpus(self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.skill_copy = self.tmp / "SKILL.md"
        shutil.copy(SKILL, self.skill_copy)
        self.addCleanup(os.environ.pop, "DOCSTACK_TECH_WRITING_SKILL", None)
        os.environ["DOCSTACK_TECH_WRITING_SKILL"] = str(self.skill_copy)

    def _live(self, payload: dict[str, Any], seen: dict[str, str] | None = None):
        """Patch _live_json, tracing, and ensure_profile for the cursor path."""
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: cursor\nbanks:\n  enabled: false\n"
        )
        original = voice_core._live_json

        def stub(provider, prompt, cfg, system, *, generation_name):  # noqa: ANN001
            if seen is not None:
                seen["prompt"] = prompt
                seen["system"] = system
            return payload

        voice_core._live_json = stub
        self.addCleanup(setattr, voice_core, "_live_json", original)
        original_op = voice_core.tracing.operation
        voice_core.tracing.operation = _no_trace
        self.addCleanup(setattr, voice_core.tracing, "operation", original_op)
        profile = {
            "corpus_version": "v",
            "empty": False,
            "conditioning_brief": "BRIEF",
        }
        original_ensure = voice_core.ensure_profile
        voice_core.ensure_profile = lambda root=None: profile
        self.addCleanup(setattr, voice_core, "ensure_profile", original_ensure)


class MalformedModelOutputTest(ReviewCoreTestCase):
    def test_non_object_violation_is_skipped_valid_kept(self) -> None:
        """A None/string in violations used to abort the whole review (AttributeError)."""
        self._live(
            {
                "violations": [
                    None,
                    "not-an-object",
                    {
                        "rule_id": "R1",
                        "severity": "warning",
                        "evidence_quote": "I think",
                        "message": "m",
                        "suggested_fix": "f",
                        "span": {"start_line": 1, "end_line": 1},
                    },
                ],
                "suppressed_voice_notes": [],
            }
        )
        result = voice_core.review_text(G1_TEXT, root=self.tmp, use_cache=False)
        self.assertNotIn("error", result)
        kept = [v for v in result["violations"] if v.get("kind") != "zone"]
        self.assertEqual([v["rule_id"] for v in kept], ["R1"])
        reasons = [r.get("reason") for r in result.get("rejected_violations") or []]
        self.assertGreaterEqual(reasons.count("not an object"), 2)

    def test_non_list_violations_is_error_free_rejection(self) -> None:
        self._live({"violations": {"rule_id": "R1"}, "suppressed_voice_notes": []})
        result = voice_core.review_text(G1_TEXT, root=self.tmp, use_cache=False)
        self.assertNotIn("error", result)
        kept = [v for v in result["violations"] if v.get("kind") != "zone"]
        self.assertEqual(kept, [])
        rejected = result.get("rejected_violations") or []
        self.assertTrue(rejected)
        self.assertTrue(any("not a list" in str(r.get("reason")) for r in rejected))
        self.assertTrue(any(v.get("kind") == "zone" for v in result["violations"]))

    def test_non_dict_suppressed_notes_are_skipped(self) -> None:
        self._live(
            {
                "violations": [],
                "suppressed_voice_notes": [
                    None,
                    "stray",
                    {"note": "one pole", "overridden_by": "R3"},
                ],
            }
        )
        result = voice_core.review_text(G1_TEXT, root=self.tmp, use_cache=False)
        self.assertNotIn("error", result)
        notes = result.get("suppressed_voice_notes") or []
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["overridden_by"], "R3")


class OverBudgetTest(ReviewCoreTestCase):
    def test_over_budget_returns_zone_and_promised_error(self) -> None:
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: mock\nbanks:\n  enabled: false\n"
            "review:\n  char_budget: 40\n"
        )
        text = G1_TEXT + " extra padding to exceed the budget."
        self.assertGreater(len(text), 40)
        result = voice_core.review_text(text, root=self.tmp, use_cache=False)
        self.assertEqual(
            result["error"],
            f"text is {len(text)} characters, over review.char_budget 40. "
            "Review it in sections. It was not truncated.",
        )
        self.assertIn("zone", result)
        self.assertIn("flaggable_metrics", result["zone"])
        self.assertIn("resolution", result["zone"])
        ids = {v["rule_id"] for v in result["violations"] if v.get("kind") == "zone"}
        self.assertIn("G1", ids)

    def test_over_budget_never_cuts_text_passed_to_zone(self) -> None:
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: mock\nbanks:\n  enabled: false\n"
            "review:\n  char_budget: 20\n"
        )
        seen: dict[str, Any] = {}
        original = forensics.check_passage

        def wrap(
            text: str,
            reference_texts: dict[str, str],
            path: str = "<stdin>",
            root: str | None = None,
        ) -> dict[str, Any]:
            seen["n"] = len(text)
            seen["root"] = root
            return original(text, reference_texts, path, root)

        forensics.check_passage = wrap  # type: ignore[method-assign]
        self.addCleanup(setattr, forensics, "check_passage", original)
        body = "I think this holds. " * 8
        voice_core.review_text(body, root=self.tmp, use_cache=False)
        self.assertEqual(seen.get("n"), len(body))
        self.assertEqual(seen.get("root"), str(self.tmp))

    def test_over_budget_zone_valueerror_returns_error_only(self) -> None:
        active = self.tmp / "references" / "active"
        (active / "b.md").unlink()
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: mock\nbanks:\n  enabled: false\n"
            "review:\n  char_budget: 10\n"
        )
        result = voice_core.review_text("x" * 40, root=self.tmp, use_cache=False)
        self.assertIn("not truncated", result["error"])
        self.assertNotIn("zone", result)
        self.assertEqual(result["violations"], [])


class ZoneV5WiringTest(ReviewCoreTestCase):
    def test_check_zone_passes_root_and_reports_ledger_ok(self) -> None:
        _write_corpus(self.tmp, provenance=True)
        result = voice_core.check_zone(G1_TEXT, root=self.tmp)
        self.assertEqual(result["ledger_variants"], "ok")
        self.assertIn("flaggable_metrics", result)
        self.assertIn("resolution", result)

    def test_check_zone_ledger_unavailable_without_table(self) -> None:
        result = voice_core.check_zone(G1_TEXT, root=self.tmp)
        self.assertEqual(result["ledger_variants"], "unavailable")

    def test_review_text_zone_dict_carries_resolution_fields(self) -> None:
        _write_corpus(self.tmp, provenance=True)
        result = voice_core.review_text(G1_TEXT, root=self.tmp, use_cache=False)
        zone = result["zone"]
        self.assertNotIn("violations", zone)
        self.assertIn("flaggable_metrics", zone)
        self.assertIn("resolution", zone)
        self.assertEqual(zone["ledger_variants"], "ok")
        self.assertTrue(any(v.get("kind") == "zone" for v in result["violations"]))


class ReviewSystemBuilderTest(unittest.TestCase):
    def test_lacking_hedge_metric_tells_model_to_judge_r4(self) -> None:
        prompt = voice_core.build_review_system(
            {
                "flaggable_metrics": [
                    "first_second_person_per_1k",
                    "question_marks_per_1k",
                ],
                "metrics": [],
            }
        )
        self.assertIn("Judge R4", prompt)
        self.assertNotIn("R4 is measured outside you", prompt)
        self.assertNotIn("hedge_per_1k is measured outside you", prompt)

    def test_flaggable_hedge_is_measured_outside(self) -> None:
        prompt = voice_core.build_review_system(
            {
                "flaggable_metrics": [
                    "hedge_per_1k",
                    "first_second_person_per_1k",
                ],
                "metrics": [],
            }
        )
        self.assertIn("hedge_per_1k is measured outside you", prompt)
        self.assertIn("R4 is measured outside you", prompt)
        self.assertNotIn("Judge R4", prompt)

    def test_weak_resolution_notes_include_value_and_range(self) -> None:
        prompt = voice_core.build_review_system(
            {
                "flaggable_metrics": [],
                "metrics": [
                    {
                        "metric": "contrast_per_1k",
                        "passage": 4.5,
                        "zone": [1.0, 3.0],
                        "status": "weak_resolution",
                        "resolution": "weak",
                    }
                ],
            }
        )
        self.assertIn("contrast_per_1k", prompt)
        self.assertIn("4.5", prompt)
        self.assertIn("1.0", prompt)
        self.assertIn("3.0", prompt)

    def test_live_path_uses_builder_for_unflaggable_r4(self) -> None:
        """Synthetic refs have no matching resolution table; hedge is not flaggable."""
        case = ReviewCoreTestCase()
        case.setUp()
        self.addCleanup(case.doCleanups)
        seen: dict[str, str] = {}
        case._live({"violations": [], "suppressed_voice_notes": []}, seen=seen)
        voice_core.review_text(G1_TEXT, root=case.tmp, use_cache=False)
        self.assertIn("Judge R4", seen["system"])
        self.assertIn("RULES", seen["prompt"])


class CacheAndVersionTest(ReviewCoreTestCase):
    def test_review_logic_version_is_3(self) -> None:
        self.assertEqual(voice_core.REVIEW_LOGIC_VERSION, "3")

    def test_cache_key_changes_when_forensics_version_changes(self) -> None:
        calls = {"n": 0}
        original = voice_core.mock_review

        def counting(text: str, profile: dict[str, Any], path: str) -> dict[str, Any]:
            calls["n"] += 1
            return original(text, profile, path)

        voice_core.mock_review = counting  # type: ignore[method-assign]
        self.addCleanup(setattr, voice_core, "mock_review", original)
        voice_core.review_text("The study was done.", root=self.tmp)
        voice_core.review_text("The study was done.", root=self.tmp)
        self.assertEqual(calls["n"], 1)
        previous = forensics.FORENSICS_VERSION
        forensics.FORENSICS_VERSION = previous + "-mut"
        self.addCleanup(setattr, forensics, "FORENSICS_VERSION", previous)
        voice_core.review_text("The study was done.", root=self.tmp)
        self.assertEqual(calls["n"], 2)

    def test_cache_key_changes_when_rules_version_changes(self) -> None:
        first = voice_core.review_text("The study was done.", root=self.tmp)
        self.skill_copy.write_text(
            self.skill_copy.read_text().replace("### R4.", "### R4. (edited)")
        )
        second = voice_core.review_text("The study was done.", root=self.tmp)
        self.assertNotEqual(first["rules_version"], second["rules_version"])


if __name__ == "__main__":
    unittest.main()
