"""Machine-wide recovery lock. Contenders are real child processes."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests.qt_support import QtTestCase

_REPO = Path(__file__).resolve().parents[1]
_BOOT = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)


def _child_main(argv: list[str]) -> int:
    mode = argv[1]
    os.environ["PROGRAMDATA"] = argv[2]
    os.environ["LOCALAPPDATA"] = argv[3]
    os.environ.pop("F5_VPN_FAULT_SIM", None)
    if mode == "fault-sim":
        os.environ["F5_VPN_FAULT_SIM"] = "1"
    result = Path(argv[4])
    from app.reboot_hold import RecoveryRunLock, recovery_lock_path, save_reboot_hold

    if mode == "hold":
        lock = RecoveryRunLock()
        if not lock.acquire():
            result.write_text("BUSY", encoding="utf-8")
            return 2
        save_reboot_hold({"netsh_reset", "launch_installer"}, boot_time=_BOOT)
        result.write_text("HELD", encoding="utf-8")
        release_flag = Path(argv[5])
        while not release_flag.exists():
            time.sleep(0.02)
        lock.release()
        result.write_text("RELEASED", encoding="utf-8")
        return 0

    if mode == "fault-sim":
        lock = RecoveryRunLock()
        ok = lock.acquire()
        result.write_text(
            ("ACQUIRED" if ok else "BUSY") + "\n" + str(recovery_lock_path()),
            encoding="utf-8",
        )
        if ok:
            time.sleep(0.2)
            lock.release()
        return 0 if ok else 2

    go = Path(argv[5])
    release_flag = Path(argv[6])
    result.write_text("READY", encoding="utf-8")
    while not go.exists():
        time.sleep(0.02)
    lock = RecoveryRunLock()
    if not lock.acquire():
        result.write_text("BUSY", encoding="utf-8")
        return 2
    result.write_text("ACQUIRED", encoding="utf-8")
    while not release_flag.exists():
        time.sleep(0.02)
    lock.release()
    return 0


def _spawn(mode: str, programdata: Path, localapp: Path, result: Path, *extra: Path) -> subprocess.Popen[bytes]:
    env = os.environ.copy()
    env.pop("F5_VPN_FAULT_SIM", None)
    env["PYTHONPATH"] = str(_REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    err_handle = open(result.with_suffix(".err"), "w", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "tests.test_recovery_run_lock", mode, str(programdata), str(localapp), str(result), *[str(item) for item in extra]],
        cwd=str(_REPO),
        env=env,
        stdin=subprocess.DEVNULL,
        stderr=err_handle,
        stdout=err_handle,
        close_fds=True,
    )


def _wait_text(path: Path, expected: set[str], timeout: float = 20.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            if text in expected or text.startswith("ACQUIRED"):
                return text
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {path}")


class TestRecoveryRunRace(unittest.TestCase):
    def test_concurrent_processes_only_one_acquires(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            programdata = root / "ProgramData"
            localapp = root / "Local"
            go = root / "go"
            release = root / "release"
            procs: list[subprocess.Popen[bytes]] = []
            results = [root / f"p{i}.txt" for i in range(6)]
            try:
                procs = [_spawn("try", programdata, localapp, path, go, release) for path in results]
                for path in results:
                    _wait_text(path, {"READY"})
                go.write_text("go", encoding="utf-8")
                for path in results:
                    _wait_text(path, {"ACQUIRED", "BUSY"})
                texts = [path.read_text(encoding="utf-8").strip() for path in results]
                self.assertEqual(texts.count("ACQUIRED"), 1)
                self.assertEqual(texts.count("BUSY"), 5)
            finally:
                release.write_text("1", encoding="utf-8")
                for proc in procs:
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()

    def test_other_account_cannot_start_and_kill_keeps_the_hold(self) -> None:
        from app.reboot_hold import RecoveryRunLock, load_reboot_hold

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            programdata = root / "ProgramData"
            user_a = root / "user-a"
            user_b = root / "user-b"
            held = root / "held.txt"
            busy = root / "busy.txt"
            release = root / "release"
            holder = _spawn("hold", programdata, user_a, held, release)
            try:
                self.assertEqual(_wait_text(held, {"HELD"}), "HELD")
                contender = _spawn("try", programdata, user_b, busy, root / "go-now", release)
                (root / "go-now").write_text("go", encoding="utf-8")
                try:
                    self.assertEqual(_wait_text(busy, {"BUSY", "ACQUIRED"}), "BUSY")
                finally:
                    contender.wait(timeout=10)
                machine = programdata / "F5_VPN_Troubleshoot" / "reboot_hold.json"
                self.assertTrue(machine.is_file())
                self.assertFalse((user_b / "F5_VPN_Troubleshoot" / "recovery_run.lock").exists())
                holder.kill()
                holder.wait(timeout=10)
                holder = None
                with mock.patch.dict(
                    os.environ,
                    {"PROGRAMDATA": str(programdata), "LOCALAPPDATA": str(user_b), "F5_VPN_FAULT_SIM": ""},
                    clear=False,
                ):
                    deadline = time.time() + 5
                    lock = RecoveryRunLock()
                    while time.time() < deadline and not lock.acquire():
                        time.sleep(0.05)
                    self.assertTrue(lock.held)
                    try:
                        state = load_reboot_hold(current_boot=_BOOT)
                        self.assertIn("netsh_reset", state.actions)
                        self.assertIn("launch_installer", state.actions)
                    finally:
                        lock.release()
            finally:
                release.write_text("1", encoding="utf-8")
                if holder is not None and holder.poll() is None:
                    holder.kill()
                    holder.wait(timeout=10)

    def test_fault_sim_lock_is_not_the_machine_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            programdata = root / "ProgramData"
            localapp = root / "Local"
            result = root / "sim.txt"
            proc = _spawn("fault-sim", programdata, localapp, result)
            try:
                proc.wait(timeout=20)
            finally:
                if proc.poll() is None:
                    proc.kill()
            text = result.read_text(encoding="utf-8")
            self.assertIn("ACQUIRED", text)
            self.assertIn("FaultSim", text)
            self.assertFalse((programdata / "F5_VPN_Troubleshoot" / "recovery_run.lock").exists())

    def test_real_programdata_shares_one_machine_mutex(self) -> None:
        from app.reboot_hold import _known_programdata, _recovery_mutex_name

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {"PROGRAMDATA": str(_known_programdata()), "F5_VPN_FAULT_SIM": ""}, clear=False):
                self.assertEqual(_recovery_mutex_name(), "Global\\F5_VPN_Troubleshoot_RecoveryRun")
            programdata = _known_programdata()
            machine_hold = programdata / "F5_VPN_Troubleshoot" / "reboot_hold.json"
            hold_existed = machine_hold.exists()
            go = root / "go"
            release = root / "release"
            results = [root / "a.txt", root / "b.txt"]
            locals_ = [root / "user-a", root / "user-b"]
            procs = [
                _spawn("try", programdata, localapp, result, go, release)
                for localapp, result in zip(locals_, results)
            ]
            try:
                for path in results:
                    _wait_text(path, {"READY"})
                go.write_text("go", encoding="utf-8")
                for path in results:
                    _wait_text(path, {"ACQUIRED", "BUSY"})
                texts = [path.read_text(encoding="utf-8").strip() for path in results]
                self.assertEqual(texts.count("ACQUIRED"), 1)
                self.assertEqual(texts.count("BUSY"), 1)
                self.assertEqual(machine_hold.exists(), hold_existed)
            finally:
                release.write_text("1", encoding="utf-8")
                for proc in procs:
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()


class TestRecoveryLockWindow(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_failed_lock_refuses_recovery_and_allows_diagnosis(self) -> None:
        import threading

        from PyQt6.QtWidgets import QMessageBox

        from app.main_window import MainWindow
        from app.reboot_hold import RECOVERY_BUSY_MESSAGE, RecoveryRunLock, load_reboot_hold, save_reboot_hold

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            release = threading.Event()
            acquired = threading.Event()

            def _hold() -> None:
                lock = RecoveryRunLock()
                if lock.acquire():
                    acquired.set()
                    release.wait(timeout=30)
                    lock.release()

            patchers = [
                mock.patch("app.reboot_hold.hold_files", return_value=[path]),
                mock.patch("app.reboot_hold.query_windows_boot_time", return_value=_BOOT),
                mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
            ]
            for patcher in patchers:
                patcher.start()
            thread = threading.Thread(target=_hold, daemon=True)
            try:
                save_reboot_hold({"netsh_reset", "launch_installer"}, paths=[path], boot_time=_BOOT)
                thread.start()
                self.assertTrue(acquired.wait(timeout=10))
                win = MainWindow()
                with (
                    mock.patch.object(QMessageBox, "information") as told,
                    mock.patch("app.reboot_hold.save_reboot_hold") as saved,
                    mock.patch("app.reboot_hold.commit_reboot_hold") as committed,
                ):
                    self.assertFalse(win._guard_before_worker(["netsh_reset"]))
                    self.assertIn(RECOVERY_BUSY_MESSAGE, told.call_args.args[2])
                    saved.assert_not_called()
                    committed.assert_not_called()
                    self.assertIsNone(win._recovery_run_lock)
                    self.assertTrue(win._guard_before_worker(["check_client_health", "collect_support_pack"]))
                    self.assertTrue(win._guard_before_worker(["reboot_now"]))
                    self.assertTrue(win._guard_before_worker(["flush_dns"]))
                state = load_reboot_hold(paths=[path], current_boot=_BOOT)
                self.assertIn("netsh_reset", state.actions)
                self.assertIn("launch_installer", state.actions)
            finally:
                release.set()
                thread.join(timeout=10)
                if "win" in locals():
                    win._release_recovery_run_lock()
                    win._pending_recheck_symptom = ""
                    win._thread = None
                    win._worker = None
                    win._diag_thread = None
                    win.close()
                for patcher in patchers:
                    patcher.stop()


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv))
