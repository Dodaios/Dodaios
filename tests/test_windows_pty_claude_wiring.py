"""Regression tests for Windows ConPTY shim wrapping and frozen Claude hook wiring."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from dodaios.agentic_ide import pane_sessions, session
from dodaios.workspace import agents as workspace_agents


class CommandPrefixLenTests(unittest.TestCase):
    def test_direct_binary_inserts_after_exe(self) -> None:
        argv = (r"C:\bin\claude.exe", "--resume", "abc")
        n = session._command_prefix_len(argv)
        self.assertEqual(n, 1)
        wired = (*argv[:n], "--settings", "hook.json", *argv[n:])
        self.assertEqual(wired, (r"C:\bin\claude.exe", "--settings", "hook.json", "--resume", "abc"))

    def test_cmd_shim_inserts_after_target_shim(self) -> None:
        argv = (r"C:\Windows\system32\cmd.exe", "/c", r"C:\npm\claude.CMD", "--resume", "abc")
        n = session._command_prefix_len(argv)
        self.assertEqual(n, 3)
        wired = (*argv[:n], "--settings", "hook.json", *argv[n:])
        self.assertEqual(
            wired,
            (
                r"C:\Windows\system32\cmd.exe",
                "/c",
                r"C:\npm\claude.CMD",
                "--settings",
                "hook.json",
                "--resume",
                "abc",
            ),
        )

    def test_powershell_file_wrapper_inserts_after_script(self) -> None:
        argv = ("pwsh.exe", "-NoLogo", "-NoProfile", "-File", r"C:\npm\claude.ps1", "--resume", "x")
        n = session._command_prefix_len(argv)
        self.assertEqual(n, 5)
        wired = (*argv[:n], "--settings", "hook.json", *argv[n:])
        self.assertEqual(
            wired,
            ("pwsh.exe", "-NoLogo", "-NoProfile", "-File", r"C:\npm\claude.ps1", "--settings", "hook.json", "--resume", "x"),
        )

    def test_node_wrapper_inserts_after_script(self) -> None:
        argv = (r"C:\Program Files\nodejs\node.exe", r"C:\npm\codex.js", "--sandbox", "read-only")
        n = session._command_prefix_len(argv)
        self.assertEqual(n, 2)


class ClaudeWinShimTests(unittest.TestCase):
    def test_claude_spec_resolves_native_exe_behind_cmd_shim(self) -> None:
        spec = workspace_agents.get_agent("claude")
        self.assertIsNotNone(spec)
        with tempfile.TemporaryDirectory() as tmp:
            npm_dir = Path(tmp)
            shim = npm_dir / "claude.CMD"
            shim.write_text("@echo off\r\n", encoding="utf-8")
            native = npm_dir / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            native.parent.mkdir(parents=True, exist_ok=True)
            native.write_bytes(b"MZ")
            resolved = workspace_agents.behind_win_shim(spec, str(shim))
            self.assertEqual(resolved, (str(native),))


class FrozenPaneSessionHookTests(unittest.TestCase):
    def test_interpreter_falls_back_to_system_python_when_frozen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            py_exe = Path(tmp) / "python.exe"
            py_exe.write_bytes(b"")
            with (
                patch.object(pane_sessions.sys, "executable", r"C:\Apps\Dodaios\DodaiosApp.exe"),
                patch.object(pane_sessions.sys, "frozen", True, create=True),
                patch.object(pane_sessions.shutil, "which", return_value=str(py_exe)),
            ):
                self.assertEqual(pane_sessions._interpreter(), py_exe)

    def test_launch_wiring_skips_gracefully_when_hook_script_missing(self) -> None:
        fake_module_file = Path(r"C:\nonexistent_dir\pane_sessions.py")
        with patch.object(pane_sessions, "__file__", str(fake_module_file)):
            argv, env = pane_sessions.launch_wiring("pane-1")
            self.assertEqual(argv, ())
            self.assertEqual(env, {})

    def test_launch_wiring_skips_gracefully_when_no_python_in_frozen_app(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            (tmp_dir / "claude_session_hook.py").write_text("# hook\n", encoding="utf-8")
            fake_mod = tmp_dir / "pane_sessions.py"
            with (
                patch.object(pane_sessions, "__file__", str(fake_mod)),
                patch.object(pane_sessions.sys, "executable", r"C:\Apps\Dodaios\DodaiosApp.exe"),
                patch.object(pane_sessions.sys, "frozen", True, create=True),
                patch.object(pane_sessions.shutil, "which", return_value=None),
            ):
                argv, env = pane_sessions.launch_wiring("pane-2")
                self.assertEqual(argv, ())
                self.assertEqual(env, {})


class PackagingSpecTests(unittest.TestCase):
    def test_spec_collects_claude_hook_and_winpty(self) -> None:
        spec_text = (
            Path(__file__).resolve().parents[1] / "packaging" / "dodaios.spec"
        ).read_text(encoding="utf-8")
        self.assertIn("claude_session_hook.py", spec_text)
        self.assertIn('collect_dynamic_libs', spec_text)
        self.assertIn('"winpty"', spec_text)


if __name__ == "__main__":
    unittest.main()
