"""Tests for variation.py ledger and seeding."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import variation  # noqa: E402

ROOT = Path(os.environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))


class LedgerTest(unittest.TestCase):
    def test_missing_table_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prov = Path(tmp) / "provenance"
            prov.mkdir()
            (prov / "x.ledger.md").write_text("# no table\n")
            r = variation.load_ledger_variants(tmp)
            self.assertEqual(r["status"], "unavailable")

    @unittest.skipUnless(ROOT.is_dir(), "sandbox root")
    def test_sandbox_ledgers_load(self) -> None:
        r = variation.load_ledger_variants(ROOT)
        self.assertEqual(r["status"], "ok")
        self.assertGreaterEqual(len(r["variants"]), 4)


class RateTest(unittest.TestCase):
    @unittest.skipUnless(ROOT.is_dir(), "sandbox root")
    def test_variant_rate_positive(self) -> None:
        r = variation.variant_rate(ROOT)
        self.assertEqual(r["status"], "ok")
        self.assertGreater(r["rate_per_1k"], 0.5)


class UnderVariationTest(unittest.TestCase):
    def test_p_zero_at_450_words(self) -> None:
        uv = variation.under_variation(450, 0.8, 0.01)
        self.assertAlmostEqual(uv["p_zero"], 0.69, delta=0.05)

    @unittest.skipUnless(ROOT.is_dir(), "sandbox root")
    def test_check_passage_ortho_note_at_450_words(self) -> None:
        sys.path.insert(0, str(LIB))
        import forensics  # noqa: E402

        refs = {
            p.name: p.read_text(encoding="utf-8")
            for p in (ROOT / "references" / "active").glob("*.md")
        }
        words = []
        while len(" ".join(words).split()) < 450:
            words.append("The measured value was recorded.")
        text = " ".join(words)
        r = forensics.check_passage(text, refs, root=str(ROOT))
        rate = variation.variant_rate(ROOT)["rate_per_1k"]
        ortho = next(m for m in r["metrics"] if m["metric"] == "orthographic_deviation")
        self.assertEqual(ortho["status"], "note")
        self.assertGreaterEqual(r["passage_words"], 440)
        self.assertAlmostEqual(
            ortho["p_zero"],
            variation.under_variation(r["passage_words"], rate, 0.01)["p_zero"],
            delta=0.02,
        )

    def test_seed_budget_rounds_half_up(self) -> None:
        self.assertEqual(variation.seed_budget(1300, 0.8), 1)
        self.assertEqual(variation.seed_budget(500, 0.8), 0)


class SeedRoundTripTest(unittest.TestCase):
    def test_choose_and_revert(self) -> None:
        text = "The ultimately predictable model uses mathematical complexity."
        variants = [
            {"variant": "ultimatly", "standard": "ultimately", "reference": "t.md"},
            {"variant": "mathmatical", "standard": "mathematical", "reference": "t.md"},
        ]
        new, log = variation.choose_seeds(text, variants, 1, key="test-key")
        self.assertNotEqual(new, text)
        back = variation.revert_seeds(new, log)
        self.assertEqual(back, text)

    def test_budget_zero_unchanged(self) -> None:
        text = "Hello world."
        out, log = variation.choose_seeds(text, [], 0, "k")
        self.assertEqual(out, text)
        self.assertEqual(log, [])

    def test_skips_fenced_code(self) -> None:
        text = "```\nultimately\n```\nThe ultimately fine."
        variants = [{"variant": "ultimatly", "standard": "ultimately", "reference": "t.md"}]
        new, log = variation.choose_seeds(text, variants, 1, "k")
        self.assertIn("ultimatly", new)
        self.assertNotIn("ultimatly", text.split("```")[1])


if __name__ == "__main__":
    unittest.main()