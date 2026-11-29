"""Regression tests for tools/docstack-live.

Agent note: the live tool is a Python script with no .py suffix. unittest loads
it with SourceFileLoader plus spec_from_loader; spec_from_file_location returns
None for that name. Fixtures are shortened from real Cursor Plugins.log lines
in session 20261129T110743 (window2 live file vs window1_wb0 dated rotate,
and the 11:59 uninstall reload that listed 18 plugins and omitted docstack).
Tests pass a temp logs_root; they never write under ~/.cursor or Cursor logs.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

LIVE_PATH = Path(__file__).resolve().parents[1] / "docstack-live"
NEW_SHA = "a1ab4814627e15f532d4f5576e62b7960dafa6cd"
OLD_SHA = "c742acc67b415337eb4e26439a2892391d3c8914"
HOST = "exthost/anysphere.cursor-agent-host"


def load_live():
    """Import tools/docstack-live despite the missing .py suffix."""
    loader = importlib.machinery.SourceFileLoader("docstack_live", str(LIVE_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    if spec is None:
        raise RuntimeError("spec_from_loader returned None for docstack-live")
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def write_plugin_log(session: Path, window: str, name: str, body: str) -> Path:
    """Write one Cursor plugin log under a fake session/window tree."""
    path = session / window / HOST / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return path


def enable_block(enabled_at: str, loaded_at: str, done_at: str, sha: str, n_plugins: int = 19) -> str:
    """One reload that lists docstack, shaped like the real BackendMarketplaceClient lines."""
    cached = f"/Users/maxholden/.cursor/plugins/cache/docstack-marketplace/docstack/{sha}"
    return (
        f"{enabled_at} [info] [info] BackendMarketplaceClient: "
        f"Adding enabled plugin: docstack from {sha} at plugins/docstack\n"
        f"{loaded_at} [info] [info] "
        f"loadFromMarketplaceSource: Found cached plugin: docstack at {cached}\n"
        f"{done_at} [info] [info] "
        f"Plugins reload completed: {n_plugins} plugins loaded "
        f"(0 extension, 0 retained), 1 failures\n"
    )


def uninstall_block() -> str:
    """Reload whose enabled list names other plugins and omits docstack.

    Copied from 2026-11-29 11:59:11 in Cursor Plugins.20261129T113753_1287b4c3.log:
    listEnabledPlugins reported 18 plugins and never emitted
    "Adding enabled plugin: docstack".
    """
    return (
        "2026-11-29 11:59:11.410 [info] [info] BackendMarketplaceClient: "
        "Adding enabled plugin: linear from dac1a08f4bd267b925460b5b8c1785f93248690b at undefined\n"
        "2026-11-29 11:59:11.410 [info] [info] BackendMarketplaceClient: "
        "Adding enabled plugin: create-plugin from ca782ed8b3c2c521cead8e1720d55c3a5dbf2347 at create-plugin\n"
        "2026-11-29 11:59:12.569 [info] [info] marketplace listEnabledPlugins completed in 1166.9ms (18 plugins)\n"
        "2026-11-29 11:59:15.037 [info] [info] "
        "Plugins reload completed: 18 plugins loaded (0 extension, 0 retained), 1 failures\n"
    )


class DocstackLiveTests(unittest.TestCase):
    """ide_log_state and the /plugins install-success wait."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.live = load_live()

    def state_from(self, files: dict[str, str]):
        """Build a temp Cursor logs tree and return ide_log_state for it."""
        tmp = Path(tempfile.mkdtemp(prefix="docstack-live-logs-"))
        session = tmp / "20261129T110743"
        session.mkdir()
        for rel, body in files.items():
            window, name = rel.split("/", 1)
            write_plugin_log(session, window, name, body)
        return self.live.ide_log_state(logs_root=tmp), tmp

    def test_live_log_name_wins_over_dated_rotate(self) -> None:
        """Glob must read Cursor Plugins.log; newest line time must beat the dated file.

        Observed: window2/Cursor Plugins.log had a1ab481 at 13:20, dated rotate had
        c742acc at 11:08, status printed enabled sha c742acc because the glob was
        `Cursor Plugins.*.log`.
        """
        st, _ = self.state_from({
            "window2/Cursor Plugins.log": enable_block(
                "2026-11-29 13:20:00.000",
                "2026-11-29 13:20:01.000",
                "2026-11-29 13:20:02.000",
                NEW_SHA,
            ),
            "window1_wb0/Cursor Plugins.20261129T110748_c3de7c4e.log": enable_block(
                "2026-11-29 11:08:00.000",
                "2026-11-29 11:08:01.000",
                "2026-11-29 11:08:02.000",
                OLD_SHA,
            ),
        })
        self.assertEqual(st["enabled_sha"], NEW_SHA)
        self.assertTrue(st["enabled_now"])
        self.assertIn(NEW_SHA, st["loaded_path"] or "")
        self.assertEqual(st["loaded_path"].rstrip("/").split("/")[-1], st["enabled_sha"])

    def test_line_timestamp_beats_glob_order(self) -> None:
        """Later line time wins even when glob yields the older sha last."""
        tmp = Path(tempfile.mkdtemp(prefix="docstack-live-glob-"))
        session = tmp / "20261129T110743"
        write_plugin_log(session, "window1", "Cursor Plugins.aaa.log", "placeholder\n")
        write_plugin_log(session, "window2", "Cursor Plugins.zzz.log", "placeholder\n")
        paths = list(session.glob(f"window*/{HOST}/Cursor Plugins.*.log"))
        self.assertEqual(len(paths), 2)
        first, last = paths[0], paths[1]
        first.write_text(enable_block(
            "2026-11-29 13:20:00.000",
            "2026-11-29 13:20:01.000",
            "2026-11-29 13:20:02.000",
            NEW_SHA,
        ))
        last.write_text(enable_block(
            "2026-11-29 11:08:00.000",
            "2026-11-29 11:08:01.000",
            "2026-11-29 11:08:02.000",
            OLD_SHA,
        ))
        st = self.live.ide_log_state(logs_root=tmp)
        self.assertEqual(st["enabled_sha"], NEW_SHA)
        self.assertTrue(st["enabled_now"])
        self.assertEqual(st["loaded_path"].rstrip("/").split("/")[-1], st["enabled_sha"])

    def test_second_reload_completed_without_list_keeps_enabled(self) -> None:
        """Two completed lines, one enabled line before the first: still enabled.

        Observed: enabled_sha=None enabled_now=False reload_count=2 when the
        second completed line reset block_sha.
        """
        body = (
            enable_block(
                "2026-11-29 13:00:00.000",
                "2026-11-29 13:00:01.000",
                "2026-11-29 13:00:02.000",
                NEW_SHA,
            )
            + "2026-11-29 13:00:07.000 [info] [info] Plugins reload completed: "
            "20 plugins loaded (0 extension, 0 retained), 1 failures\n"
        )
        st, _ = self.state_from({
            "window1/Cursor Plugins.dated.log": body,
        })
        self.assertEqual(st["enabled_sha"], NEW_SHA)
        self.assertTrue(st["enabled_now"])
        self.assertEqual(st["reload_count"], 2)

    def test_uninstall_reload_clears_enabled(self) -> None:
        """A reload that lists other plugins and omits docstack is an uninstall."""
        body = (
            enable_block(
                "2026-11-29 11:55:06.000",
                "2026-11-29 11:55:08.000",
                "2026-11-29 11:55:08.631",
                OLD_SHA,
            )
            + uninstall_block()
        )
        st, _ = self.state_from({
            "window1_wb0/Cursor Plugins.20261129T113753_1287b4c3.log": body,
        })
        self.assertIsNone(st["enabled_sha"])
        self.assertFalse(st["enabled_now"])
        self.assertEqual(st["reload_count"], 2)

    def test_install_success_rejects_installed_tab(self) -> None:
        """The Installed tab label is not the /plugins install toast."""
        pat = re.compile(self.live.INSTALL_SUCCESS)
        self.assertIsNone(pat.search("Type to search\nInstalled  Marketplace\n"))

    def test_install_success_rejects_uninstalled(self) -> None:
        """Uninstalled must not count as install success."""
        pat = re.compile(self.live.INSTALL_SUCCESS)
        self.assertIsNone(pat.search("docstack Uninstalled"))
        self.assertIsNone(pat.search("Uninstalled"))

    def test_install_success_matches_cli_toast(self) -> None:
        """agent 2026.11.22 prints `Installed {name} (user scope)` after installUserPlugin."""
        pat = re.compile(self.live.INSTALL_SUCCESS)
        self.assertIsNotNone(pat.search("Installed docstack (user scope)"))
        self.assertIsNotNone(pat.search("Installed docstack"))


if __name__ == "__main__":
    unittest.main()
