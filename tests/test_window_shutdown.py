"""The real MainWindow exits cleanly from every state, including the process exit code."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.shutdown_child import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent


def run_scenario(name: str) -> tuple[int, str]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = dict(os.environ)
        env.update(
            LOCALAPPDATA=str(root / "LocalAppData"),
            PROGRAMDATA=str(root / "ProgramData"),
            F5_SHUTDOWN_ROOT=str(root),
            F5_VPN_TEST_MODE="1",
            PYTHONUTF8="1",
            QT_FORCE_STDERR_LOGGING="1",
        )
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        for folder in ("LocalAppData", "ProgramData", "Desktop"):
            (root / folder).mkdir()
        done = subprocess.run(
            [sys.executable, "-m", "tests.shutdown_child", name],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=150,
        )
        return done.returncode, done.stdout


class WindowShutdownTests(unittest.TestCase):
    pass


def _make_test(name: str):
    def test(self) -> None:
        code, output = run_scenario(name)
        self.assertIn(f"[SHUTDOWN-END] {name} code=0 errors=0", output)
        self.assertNotIn("QThread: Destroyed", output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(code, 0, output)

    return test


for _name in SCENARIOS:
    setattr(WindowShutdownTests, f"test_{_name}", _make_test(_name))


if __name__ == "__main__":
    unittest.main()
