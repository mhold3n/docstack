"""Forensic zone v4: prose splitting, empirical zones, sensitivity, FP helper."""

from __future__ import annotations

import os
import random
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(TESTS))

import forensics  # noqa: E402
from fp_measurement import defect_a_rates, holdout_fp_rates, load_references  # noqa: E402

ROOT = Path(os.environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))


class ProseSplitTest(unittest.TestCase):
    def test_dr_honorific_not_fragment(self) -> None:
        text = "Dr. Smith measured the flow. " * 30
        sents = forensics.prose_sentences(text)
        self.assertEqual(len(sents), 30)
        self.assertTrue(all(s.words > 3 for s in sents))

    def test_fullwidth_sentence_boundary(self) -> None:
        text = "First point made。Second starts here."
        sents = forensics.prose_sentences(text)
        self.assertEqual(len(sents), 2)

    def test_appendix_and_table_labels_still_work(self) -> None:
        sents = forensics.prose_sentences(
            "Eqn. 3 shows the result. See Appendix I. Table 1. Values follow."
        )
        texts = [s.text for s in sents]
        self.assertEqual(len(texts), 2)


class VersionTest(unittest.TestCase):
    def test_forensics_version_is_4(self) -> None:
        self.assertEqual(forensics.FORENSICS_VERSION, "4")

    def test_window_buckets_are_documented(self) -> None:
        self.assertIn(450, forensics.WINDOW_BUCKETS)
        self.assertEqual(forensics.MIN_PASSAGE_WORDS, 100)


class DefectATest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_legacy_contiguous_slice_fp_reproduces_high_rate(self) -> None:
        refs = load_references(ROOT)
        stats = defect_a_rates(refs, draws=400, seed=0)
        self.assertGreater(stats["contiguous_fp_rate"], 0.20)


class HoldoutTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_v4_holdout_fp_is_honest_not_zero(self) -> None:
        """607d21e hit 0% by widening bounds; v4 must not repeat that."""
        refs = load_references(ROOT)
        after = holdout_fp_rates(refs, draws=200, seed=0, legacy=False)
        self.assertGreater(after["any_fp_rate"], 0.01)
        legacy_after = holdout_fp_rates(refs, draws=200, seed=0, legacy=True)
        self.assertLess(after["any_fp_rate"], legacy_after["any_fp_rate"] + 0.15)


class SensitivityTest(unittest.TestCase):
    def test_g1_person_mash_flags(self) -> None:
        text = "I think you fail. " * 20
        refs = load_references(ROOT) if ROOT.is_dir() else {
            "a.md": "The study was done. It may suggest a limit.",
            "b.md": "The engineers compared models. This is not established.",
        }
        r = forensics.check_passage(text, refs)
        metrics = {v["metric"] for v in r["violations"]}
        self.assertIn("first_second_person_per_1k", metrics)

    def test_uniform_long_sentences_flag_r3(self) -> None:
        long_sent = " ".join(["Word"] * 45) + ". "
        refs = load_references(ROOT) if ROOT.is_dir() else {
            "a.md": "The study was done.",
            "b.md": "The engineers compared models.",
        }
        r = forensics.check_passage(long_sent * 20, refs)
        self.assertTrue(
            any(v["metric"] == "long_sentence_share" for v in r["violations"]),
            r["violations"],
        )

    def test_hedge_surplus_flags(self) -> None:
        body = " ".join(
            "The result may suggest a limit that could change under other conditions." for _ in range(40)
        )
        refs = load_references(ROOT) if ROOT.is_dir() else {
            "a.md": "The study was done.",
            "b.md": "The engineers compared models.",
        }
        r = forensics.check_passage(body, refs)
        self.assertTrue(
            any(v["metric"] == "hedge_per_1k" for v in r["violations"]),
            r["violations"],
        )

    def test_probe_bad_flags_when_root_set(self) -> None:
        probe = Path("/tmp/probe/probe-bad.md")
        if not probe.is_file():
            self.skipTest("probe-bad.md absent")
        refs = load_references(ROOT)
        r = forensics.check_passage(probe.read_text(), refs, root=str(ROOT))
        self.assertGreater(len(r["violations"]), 0)


class CheckPassageShapeTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_genre_note_and_window_counts(self) -> None:
        refs = load_references(ROOT)
        r = forensics.check_passage("The study was completed.", refs, root=str(ROOT))
        self.assertIn("genre_note", r)
        self.assertIn("window_counts", r)
        self.assertEqual(r["forensics_version"], "4")
        self.assertIn("bucket", r)


if __name__ == "__main__":
    unittest.main()