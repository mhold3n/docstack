"""Tests for the default Cursor agent model used by the voice runtime.

Agent note: the benchmark model is ``voice_core.CURSOR_DEFAULT_MODEL``. The
default applies only when config.yaml leaves ``cursor.model`` unset or empty. An
explicit model in config.yaml must win. These tests read config through
``load_config`` on temp roots, so they never touch ~/.cursor.

Run: ``cd plugins/docstack && python -m unittest voice.tests.test_default_model``
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

VOICE_LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(VOICE_LIB))

import voice_core  # noqa: E402


class DefaultModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_benchmark_default_is_medium_fast(self) -> None:
        self.assertEqual(voice_core.CURSOR_DEFAULT_MODEL, "grok-4.7-medium-fast")

    def test_unset_model_takes_the_benchmark_default(self) -> None:
        (self.root / "config.yaml").write_text("provider: cursor\ncursor:\n  timeout_sec: 900\n")
        cfg = voice_core.load_config(self.root)
        self.assertEqual(cfg["cursor"]["model"], voice_core.CURSOR_DEFAULT_MODEL)
        self.assertEqual(cfg["cursor"]["timeout_sec"], 900)

    def test_explicit_model_overrides_the_default(self) -> None:
        (self.root / "config.yaml").write_text(
            "provider: cursor\ncursor:\n  model: grok-4.7-high\n"
        )
        cfg = voice_core.load_config(self.root)
        self.assertEqual(cfg["cursor"]["model"], "grok-4.7-high")


if __name__ == "__main__":
    unittest.main()
