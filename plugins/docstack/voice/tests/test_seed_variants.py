"""Tests for opt-in variation seeding (``voice_core.seed_variants``).

Agent note. Seeding replaces budgeted standard spellings in a deliverable with
the writer's recorded variants from the ledger table. These tests pin:

  * opt-in is strict: anything but an explicit ``True`` seeds nothing;
  * a missing ledger table is reported as ``unavailable``, never a silent pass;
  * the budget is zero below about 1,300 words at the measured rate, so short
    text is returned unchanged;
  * seeding is reversible: ``revert_seeds`` on the log restores the input;
  * the MCP tool list names ``seed_variants``.

Each test builds its own temp voice root, so ``~/.cursor`` is never touched.

Run from ``plugins/docstack``:
    python -m unittest voice.tests.test_seed_variants
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import variation  # noqa: E402
import voice_core  # noqa: E402

SERVER = Path(__file__).resolve().parents[1] / "mcp" / "server.py"

LEDGER_TABLE = """
## Recorded orthographic variants

| variant | standard | reference |
| --- | --- | --- |
| ultimatly | ultimately | ref.md |
| complecity | complexity | ref.md |
"""

# Reference text at a realistic density: two variants in about 1,400 words, so
# the measured rate is about 1.4 per 1,000 words, close to the live corpus rate.
REFERENCE = (
    "The solver was ultimatly chosen. Its complecity was low. "
    + "The method is stable and well tested. " * 200
)

# A passage well above the 1,300-word threshold, with standard forms to seed.
LONG_DRAFT = (
    "The solver was ultimately chosen for this study. "
    "Its complexity stays bounded across the whole range. " * 120
)


class SeedVariantsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "config.yaml").write_text("enabled: true\nprovider: mock\n")
        active = self.root / "references" / "active"
        active.mkdir(parents=True)
        (active / "ref.md").write_text(REFERENCE)
        (self.root / "provenance").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_ledger(self, body: str) -> None:
        (self.root / "provenance" / "ref.ledger.md").write_text(body)

    def test_opt_in_must_be_strictly_true(self) -> None:
        self._write_ledger(LEDGER_TABLE)
        for flag in (False, None, "true", 1):
            with self.subTest(flag=flag):
                out = voice_core.seed_variants(
                    LONG_DRAFT, path="d.md", opt_in=flag, root=self.root
                )
                self.assertEqual(out["text"], LONG_DRAFT)
                self.assertEqual(out["variation_log"], [])
                self.assertIn("opt-in", out["error"])

    def test_missing_table_is_reported_unavailable(self) -> None:
        out = voice_core.seed_variants(
            LONG_DRAFT, path="d.md", opt_in=True, root=self.root
        )
        self.assertEqual(out["ledger_variants"], "unavailable")
        self.assertEqual(out["text"], LONG_DRAFT)
        self.assertEqual(out["variation_log"], [])

    def test_short_text_gets_zero_budget(self) -> None:
        self._write_ledger(LEDGER_TABLE)
        short = "The solver was ultimately chosen."
        out = voice_core.seed_variants(short, path="s.md", opt_in=True, root=self.root)
        self.assertEqual(out["budget"], 0)
        self.assertEqual(out["text"], short)
        self.assertEqual(out["variation_log"], [])

    def test_long_text_seeds_and_reverts_exactly(self) -> None:
        self._write_ledger(LEDGER_TABLE)
        out = voice_core.seed_variants(
            LONG_DRAFT, path="d.md", opt_in=True, root=self.root
        )
        self.assertEqual(out["ledger_variants"], "ok")
        self.assertGreater(out["budget"], 0)
        self.assertEqual(len(out["variation_log"]), out["applied"])
        self.assertGreater(out["applied"], 0)
        self.assertNotEqual(out["text"], LONG_DRAFT)
        for entry in out["variation_log"]:
            self.assertIn(entry["variant"], out["text"])
        restored = variation.revert_seeds(out["text"], out["variation_log"])
        self.assertEqual(restored, LONG_DRAFT)

    def test_seeding_is_deterministic_for_the_same_input(self) -> None:
        self._write_ledger(LEDGER_TABLE)
        a = voice_core.seed_variants(LONG_DRAFT, path="d.md", opt_in=True, root=self.root)
        b = voice_core.seed_variants(LONG_DRAFT, path="d.md", opt_in=True, root=self.root)
        self.assertEqual(a["text"], b["text"])
        self.assertEqual(a["variation_log"], b["variation_log"])

    def test_server_declares_the_tool(self) -> None:
        tree = ast.parse(SERVER.read_text(encoding="utf-8"))
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "TOOLS" for t in node.targets
            ):
                for item in ast.walk(node.value):
                    if isinstance(item, ast.Dict):
                        for k, v in zip(item.keys, item.values):
                            if (
                                isinstance(k, ast.Constant)
                                and k.value == "name"
                                and isinstance(v, ast.Constant)
                            ):
                                names.add(str(v.value))
        self.assertIn("seed_variants", names)


if __name__ == "__main__":
    unittest.main()
