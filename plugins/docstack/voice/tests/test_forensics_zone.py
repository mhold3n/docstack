"""Forensic zone v5: resolution table, empirical zones, FP helper."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(TESTS))

import forensics  # noqa: E402
from fp_measurement import (  # noqa: E402
    holdout_fp_rates,
    load_references,
    reference_corpus_sha256,
)

ROOT = Path(os.environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))
RESOLUTION_PATH = LIB / "zone_resolution.json"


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
    def test_forensics_version_is_5(self) -> None:
        self.assertEqual(forensics.FORENSICS_VERSION, "5")

    def test_window_buckets_are_documented(self) -> None:
        self.assertIn(450, forensics.WINDOW_BUCKETS)
        self.assertEqual(forensics.MIN_PASSAGE_WORDS, 100)


class ResolutionTableTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_table_hash_matches_sandbox_references(self) -> None:
        refs = load_references(ROOT)
        self.assertTrue(RESOLUTION_PATH.is_file())
        doc = json.loads(RESOLUTION_PATH.read_text(encoding="utf-8"))
        self.assertEqual(doc["reference_corpus_sha256"], reference_corpus_sha256(refs))

    @unittest.skipUnless(ROOT.is_dir() and RESOLUTION_PATH.is_file(), "sandbox/table missing")
    def test_stale_table_hash_fails_until_regenerated(self) -> None:
        """Changing references without regenerating the table must yield resolution stale."""
        refs = load_references(ROOT)
        backup = RESOLUTION_PATH.read_text(encoding="utf-8")
        try:
            doc = json.loads(backup)
            doc["reference_corpus_sha256"] = "0" * 64
            RESOLUTION_PATH.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
            state = forensics.load_resolution_state(refs)
            self.assertEqual(state.status, "stale")
            r = forensics.check_passage("The study was done. " * 40, refs)
            self.assertEqual(r["resolution"], "stale")
            self.assertEqual(r["regenerate_resolution_command"], doc["regenerate_command"])
        finally:
            RESOLUTION_PATH.write_text(backup, encoding="utf-8")


class ResolutionBehaviorTest(unittest.TestCase):
  @unittest.skipUnless(ROOT.is_dir() and RESOLUTION_PATH.is_file(), "sandbox/table missing")
  def test_weak_metric_outside_range_is_not_violation(self) -> None:
      refs = load_references(ROOT)
      body = (
          "However, rather than the first model, the second differs although while "
          "the limit holds. "
      ) * 60
      r = forensics.check_passage(body, refs)
      self.assertNotIn(
          "contrast_per_1k",
          {v["metric"] for v in r["violations"]},
      )
      row = next(m for m in r["metrics"] if m["metric"] == "contrast_per_1k")
      self.assertIn(row["status"], ("weak_resolution", "in_zone"))
      self.assertEqual(row["resolution"], "weak")

  @unittest.skipUnless(ROOT.is_dir() and RESOLUTION_PATH.is_file(), "sandbox/table missing")
  def test_flaggable_metric_outside_range_is_violation(self) -> None:
      refs = load_references(ROOT)
      body = " ".join(
          "The result may suggest a limit that could change under other conditions." for _ in range(120)
      )
      r = forensics.check_passage(body, refs)
      self.assertIn("hedge_per_1k", r["flaggable_metrics"])
      self.assertIn(
          "hedge_per_1k",
          {v["metric"] for v in r["violations"]},
          r["violations"],
      )

  def test_missing_table_makes_statistical_unmeasured(self) -> None:
      table_path = LIB / "zone_resolution.json"
      backup = table_path.read_text(encoding="utf-8") if table_path.is_file() else None
      if table_path.is_file():
          table_path.unlink()
      try:
          refs = {
              "a.md": "The study was done. " * 80,
              "b.md": "The engineers compared models. " * 80,
          }
          flat = " ".join(
              "The pipe carries water at a constant temperature through the loop." for _ in range(80)
          )
          r = forensics.check_passage(flat, refs)
          self.assertEqual(r["resolution"], "missing")
          self.assertIn("regenerate_resolution_command", r)
          self.assertNotIn(
              "hedge_per_1k",
              {v["metric"] for v in r["violations"]},
          )
          row = next(m for m in r["metrics"] if m["metric"] == "hedge_per_1k")
          self.assertEqual(row["status"], "resolution_unmeasured")
      finally:
          if backup is not None:
              table_path.write_text(backup, encoding="utf-8")

  def test_g1_person_mash_flags(self) -> None:
      text = "I think you fail. " * 20
      refs = load_references(ROOT) if ROOT.is_dir() else {
          "a.md": "The study was done. It may suggest a limit.",
          "b.md": "The engineers compared models. This is not established.",
      }
      r = forensics.check_passage(text, refs)
      metrics = {v["metric"] for v in r["violations"]}
      self.assertIn("first_second_person_per_1k", metrics)

  @unittest.skipUnless(ROOT.is_dir() and RESOLUTION_PATH.is_file(), "sandbox/table missing")
  def test_stale_hash_zero_statistical_flags(self) -> None:
      refs = load_references(ROOT)
      tampered = dict(refs)
      tampered["a.md"] = refs["ascexmpl-CPH-damping-report.md"] + " "
      r = forensics.check_passage("The study was done. " * 80, tampered)
      self.assertEqual(r["resolution"], "stale")
      stat_violations = [
          v for v in r["violations"]
          if v["metric"] in forensics.STATISTICAL_METRIC_IDS
      ]
      self.assertEqual(stat_violations, [])


class DefectATest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_legacy_contiguous_slice_fp_reproduces_high_rate(self) -> None:
        from fp_measurement import defect_a_rates

        refs = load_references(ROOT)
        stats = defect_a_rates(refs, draws=400, seed=0)
        self.assertGreater(stats["contiguous_fp_rate"], 0.20)


class HoldoutTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_v5_holdout_fp_with_power_path_is_honest(self) -> None:
        refs = load_references(ROOT)
        after = holdout_fp_rates(refs, draws=200, seed=0, legacy=False, power_measure=True)
        self.assertGreater(after["any_fp_rate"], 0.01)


class CheckPassageShapeTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root missing")
    def test_genre_note_and_flaggable_metrics(self) -> None:
        refs = load_references(ROOT)
        r = forensics.check_passage("The study was completed. " * 40, refs, root=str(ROOT))
        self.assertIn("genre_note", r)
        self.assertIn("window_counts", r)
        self.assertEqual(r["forensics_version"], "5")
        self.assertIn("flaggable_metrics", r)
        self.assertIn("resolution", r)


if __name__ == "__main__":
    unittest.main()