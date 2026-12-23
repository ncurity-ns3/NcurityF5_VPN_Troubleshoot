"""Every external command must end within a known time."""

from __future__ import annotations

import ast
import subprocess
import sys
import time
import unittest
from pathlib import Path

from app.winproc import run_silent

ROOT = Path(__file__).resolve().parents[1]


class CommandTimeoutTests(unittest.TestCase):
    def test_output_and_exit_code_are_returned(self) -> None:
        code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
        done = run_silent([sys.executable, "-c", code], timeout=30)
        self.assertEqual(done.returncode, 3)
        self.assertEqual(done.stdout.strip(), b"out")
        self.assertEqual(done.stderr.strip(), b"err")

    @unittest.skipUnless(sys.platform == "win32", "Windows pipe behaviour")
    def test_child_holding_the_output_does_not_extend_the_timeout(self) -> None:
        # Runs in its own process so the exit code with a blocked reader is checked too.
        code = (
            "import subprocess, time\n"
            "from app.winproc import run_silent\n"
            "start = time.monotonic()\n"
            "try:\n"
            "    run_silent(['cmd.exe', '/c', 'ping -n 26 127.0.0.1'], timeout=1)\n"
            "except subprocess.TimeoutExpired:\n"
            "    print('timeout', time.monotonic() - start)\n"
        )
        start = time.monotonic()
        done = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith("timeout"), done.stdout)
        self.assertLess(float(done.stdout.split()[1]), 15)
        self.assertLess(time.monotonic() - start, 22)

    def test_recovery_and_collection_commands_have_a_time_limit(self) -> None:
        tree = ast.parse((ROOT / "app" / "actions.py").read_text(encoding="utf-8"))
        missing = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"_run", "run_silent", "run_powershell_silent"}
            and not any(keyword.arg == "timeout" for keyword in node.keywords)
        ]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
