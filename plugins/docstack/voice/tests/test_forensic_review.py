"""Tests for the rule loader, the forensic zone check, and the merged review.

Agent note. Run with ``python3 -m unittest voice/tests/test_forensic_review.py``
from the plugin root (or ``python3 -m unittest discover -s voice/tests -p
'test_forensic*.py'``). No network and no model: the provider is ``mock`` or
``voice_core._live_json`` is replaced by a stub. Reference reports here are
synthetic so the tests do not depend on ``~/.cursor/voice``.

What is asserted, by intent:
  * Rules come from the skill file itself, and editing the skill changes the
    version that keys the review cache.
  * The zone check flags what the references never show (first person, a
    question mark) at any length, and stays silent on sampling noise.
  * review_text returns zone violations tagged with a skill rule id, validates
    model-written rule ids, and never serves a cached verdict from old rules.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
MCP = Path(__file__).resolve().parents[1] / "mcp"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(MCP))

import forensics  # noqa: E402
import server  # noqa: E402
import skill_rules  # noqa: E402
import voice_core  # noqa: E402

SKILL = LIB.parents[1] / "skills" / "technical-writing" / "SKILL.md"

# Two synthetic references with different rhythm, so the zone has width.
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
REFS = {"a.md": REF_A, "b.md": REF_B}


class SkillRulesTest(unittest.TestCase):
    def test_loads_every_rule_in_order(self) -> None:
        rules = skill_rules.load_rules(SKILL)
        self.assertEqual(rules.ids[:3], ("R1", "R2", "R3"))
        self.assertIn("R18", rules.ids)
        self.assertEqual(rules.ids[-5:], ("G1", "G2", "G3", "G4", "G5"))
        self.assertIn("Unslop: what still applies", rules.text)

    def test_version_follows_the_skill_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "SKILL.md"
            shutil.copy(SKILL, copy)
            before = skill_rules.load_rules(copy).version
            copy.write_text(copy.read_text().replace("### R4.", "### R4. (edited)"))
            self.assertNotEqual(before, skill_rules.load_rules(copy).version)

    def test_missing_or_malformed_skill_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(Path(tmp) / "absent.md")
            bad = Path(tmp) / "bad.md"
            bad.write_text("# no rule section here\n")
            with self.assertRaises(skill_rules.SkillRulesError):
                skill_rules.load_rules(bad)


class TailMathTest(unittest.TestCase):
    def test_poisson_and_binomial_tails_match_hand_values(self) -> None:
        self.assertAlmostEqual(forensics.poisson_sf(3, 1.0), 0.0803014, places=6)
        self.assertAlmostEqual(forensics.poisson_cdf(0, 1.0), 0.3678794, places=6)
        self.assertAlmostEqual(forensics.binom_sf(3, 10, 0.1), 0.0701908, places=6)
        self.assertEqual(forensics.poisson_sf(1, 0.0), 0.0)
        self.assertEqual(forensics.binom_sf(1, 5, 0.0), 0.0)


class ZoneTest(unittest.TestCase):
    def test_one_reference_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            forensics.derive_zone({"a.md": REF_A})

    def test_each_reference_sits_inside_its_own_zone(self) -> None:
        for name, body in REFS.items():
            result = forensics.check_passage(body, REFS, name)
            self.assertEqual(result["violations"], [], name)

    def test_extraction_artifacts_are_not_prose(self) -> None:
        sents = forensics.prose_sentences(
            "Eqn. 3 shows the result. See Appendix I. Table 1. Values follow.\n\nwhere\n"
        )
        texts = [s.text for s in sents]
        self.assertIn("Eqn. 3 shows the result.", texts)
        self.assertNotIn("where", [t.lower() for t in texts])
        m = forensics.measure("See Appendix I for the data. The study used 4 sets.")
        self.assertEqual(m["metrics"]["first_second_person_per_1k"]["count"], 0)

    def test_first_person_and_question_flag_at_any_length(self) -> None:
        result = forensics.check_passage("I think this is wrong. Does it hold?", REFS)
        flagged = {(v["rule_id"], v["metric"]) for v in result["violations"]}
        self.assertIn(("G1", "first_second_person_per_1k"), flagged)
        self.assertIn(("G1", "question_marks_per_1k"), flagged)
        for v in result["violations"]:
            self.assertEqual(v["kind"], "zone")
            self.assertEqual(v["file"], "<stdin>")

    def test_short_text_with_no_hedge_is_sampling_noise_not_a_breach(self) -> None:
        short = "The sensor sits at the pipe centre. The flow was computed."
        result = forensics.check_passage(short, REFS)
        self.assertNotIn("R4", [v["rule_id"] for v in result["violations"]])

    def test_long_text_without_stale_resolution_does_not_fake_r4_r6(self) -> None:
        """Synthetic refs lack a matching resolution table; v5 must not invent statistical flags."""
        flat = " ".join(
            "The pipe carries water at a constant temperature through the loop." for _ in range(80)
        )
        result = forensics.check_passage(flat, REFS)
        self.assertIn(result["resolution"], ("stale", "missing"))
        rules = {v["rule_id"] for v in result["violations"]}
        self.assertNotIn("R4", rules)
        self.assertNotIn("R6", rules)
        hedge_row = next(m for m in result["metrics"] if m["metric"] == "hedge_per_1k")
        self.assertEqual(hedge_row["status"], "resolution_unmeasured")


class ReviewTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="voice-test-"))
        active = self.tmp / "references" / "active"
        active.mkdir(parents=True)
        for name, body in REFS.items():
            (active / name).write_text(body)
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: mock\nbanks:\n  enabled: false\n"
        )
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.skill_copy = self.tmp / "SKILL.md"
        shutil.copy(SKILL, self.skill_copy)
        self.addCleanup(os.environ.pop, "DOCSTACK_TECH_WRITING_SKILL", None)
        os.environ["DOCSTACK_TECH_WRITING_SKILL"] = str(self.skill_copy)

    def test_mock_review_returns_zone_violations_with_skill_rule_ids(self) -> None:
        result = voice_core.review_text(
            "I think this is wrong. Does it hold?", root=self.tmp, use_cache=False
        )
        ids = {v["rule_id"] for v in result["violations"] if v.get("kind") == "zone"}
        self.assertEqual(ids, {"G1"})
        self.assertEqual(result["rules_version"], skill_rules.load_rules(self.skill_copy).version)
        self.assertIn("metrics", result["zone"])

    def test_text_over_budget_is_refused_not_truncated(self) -> None:
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: mock\nbanks:\n  enabled: false\nreview:\n  char_budget: 50\n"
        )
        result = voice_core.review_text("x " * 100, root=self.tmp, use_cache=False)
        self.assertIn("not truncated", result["error"])
        self.assertEqual(result["violations"], [])

    def test_missing_skill_is_an_error_not_a_silent_pass(self) -> None:
        os.environ["DOCSTACK_TECH_WRITING_SKILL"] = str(self.tmp / "absent.md")
        result = voice_core.review_text("A sentence.", root=self.tmp, use_cache=False)
        self.assertIn("cannot read technical-writing skill", result["error"])

    def test_live_path_validates_ids_and_merges_zone(self) -> None:
        (self.tmp / "config.yaml").write_text(
            "enabled: true\nprovider: cursor\nbanks:\n  enabled: false\n"
        )
        original = voice_core._live_json
        seen: dict[str, str] = {}

        def stub(provider, prompt, cfg, system, *, generation_name):  # noqa: ANN001
            seen["prompt"] = prompt
            return {
                "violations": [
                    {"rule_id": "R1", "severity": "warning", "evidence_quote": "I think",
                     "message": "m", "suggested_fix": "f", "span": {"start_line": 1, "end_line": 1}},
                    {"rule_id": "voice:tone", "evidence_quote": "not in text", "message": "m", "severity": "high"},
                    {"rule_id": "made_up_rule", "message": "m"},
                ],
                "suppressed_voice_notes": [{"note": "one pole", "overridden_by": "R3"}],
            }

        voice_core._live_json = stub
        self.addCleanup(setattr, voice_core, "_live_json", original)

        # The user's Langfuse keys are loaded in this environment. A test must
        # never send traces, so replace the tracing span with a local no-op.
        class _Span:
            def update(self, **_kw: object) -> None:
                return None

        @contextlib.contextmanager
        def no_trace(**_kw: object):  # noqa: ANN202
            yield _Span()

        original_op = voice_core.tracing.operation
        voice_core.tracing.operation = no_trace
        self.addCleanup(setattr, voice_core.tracing, "operation", original_op)
        profile = {"corpus_version": "v", "empty": False, "conditioning_brief": "BRIEF-END-MARKER"}
        original_ensure = voice_core.ensure_profile
        voice_core.ensure_profile = lambda root=None: profile
        self.addCleanup(setattr, voice_core, "ensure_profile", original_ensure)

        result = voice_core.review_text("I think this holds. Does it?", root=self.tmp, use_cache=False)
        by_id = {v["rule_id"]: v for v in result["violations"] if v.get("kind") != "zone"}
        self.assertEqual(set(by_id), {"R1", "voice:tone"})
        self.assertEqual(by_id["R1"]["kind"], "rule")
        self.assertEqual(by_id["R1"]["severity"], "warning")
        self.assertEqual(by_id["voice:tone"]["severity"], "error")
        self.assertTrue(by_id["R1"]["quote_verified"])
        self.assertEqual(by_id["voice:tone"]["kind"], "voice")
        self.assertFalse(by_id["voice:tone"]["quote_verified"])
        self.assertEqual(result["rejected_violations"][0]["rule_id"], "made_up_rule")
        self.assertEqual(result["suppressed_voice_notes"][0]["overridden_by"], "R3")
        self.assertTrue(any(v["kind"] == "zone" for v in result["violations"]))
        # The prompt carries the whole profile and the rule text, not a 6000-character cut.
        self.assertIn("BRIEF-END-MARKER", seen["prompt"])
        self.assertIn("R18", seen["prompt"])

    def test_editing_the_skill_invalidates_cached_reviews(self) -> None:
        first = voice_core.review_text("The study was done.", root=self.tmp)
        self.skill_copy.write_text(
            self.skill_copy.read_text().replace("### R4.", "### R4. (edited)")
        )
        second = voice_core.review_text("The study was done.", root=self.tmp)
        self.assertNotEqual(first["rules_version"], second["rules_version"])


class McpJobTest(unittest.TestCase):
    """start_review and get_review keep each MCP request short and idempotent."""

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

    def test_start_is_idempotent_while_running_and_get_returns_the_result(self) -> None:
        release = threading.Event()

        def slow(text, *, path="<stdin>", root=None, use_cache=True):  # noqa: ANN001
            release.wait(5)
            return {"violations": [], "provider": "stub"}

        voice_core.review_text = slow
        first = server.start_review("Some text.", "p.md")
        second = server.start_review("Some text.", "p.md")
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertTrue(second["reused"])
        running = server.get_review(first["job_id"], 0.2)
        self.assertEqual(running["status"], "running")
        release.set()
        done = server.get_review(first["job_id"], 5)
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["result"]["provider"], "stub")

    def test_a_crashing_review_is_reported_as_failed(self) -> None:
        def boom(text, *, path="<stdin>", root=None, use_cache=True):  # noqa: ANN001
            raise RuntimeError("boom")

        voice_core.review_text = boom
        job = server.start_review("x", "p.md")
        out = server.get_review(job["job_id"], 5)
        self.assertEqual(out["status"], "failed")
        self.assertIn("boom", out["error"])

    def test_unknown_job_is_explicit(self) -> None:
        self.assertEqual(server.get_review("nope", 0)["status"], "unknown")

    def test_wait_is_capped_below_the_mcp_limit(self) -> None:
        self.assertLessEqual(server._WAIT_MAX_SEC, 40)


class CheckZoneToolTest(unittest.TestCase):
    def test_check_zone_needs_no_model_and_reports_g1(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="voice-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        active = tmp / "references" / "active"
        active.mkdir(parents=True)
        for name, body in REFS.items():
            (active / name).write_text(body)
        (tmp / "config.yaml").write_text("enabled: true\nprovider: cursor\nbanks:\n  enabled: false\n")
        result = voice_core.check_zone("I think so. Does it?", root=tmp)
        self.assertEqual({v["rule_id"] for v in result["violations"]}, {"G1"})

    def test_empty_corpus_is_explicit(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="voice-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "references" / "active").mkdir(parents=True)
        (tmp / "config.yaml").write_text("enabled: true\nbanks:\n  enabled: false\n")
        self.assertTrue(voice_core.check_zone("A.", root=tmp)["empty_corpus"])


if __name__ == "__main__":
    unittest.main()
