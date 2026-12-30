"""Reboot-limit bypass: system-change steps, shared file, and another account."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.reboot_hold import (
    commit_reboot_hold,
    load_reboot_hold,
    recovery_id_for_step,
    save_reboot_hold,
)
from tests.qt_support import QtTestCase


def _boot(minutes: int = 0) -> datetime:
    return datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)


class TestStepMapping(unittest.TestCase):
    def test_system_changes_map_and_safe_steps_do_not(self) -> None:
        self.assertEqual(recovery_id_for_step("remove_edge_client"), "reinstall_edge_client")
        self.assertEqual(recovery_id_for_step("remove_miniports"), "repair_wan_miniport")
        self.assertEqual(recovery_id_for_step("rescan_devices"), "repair_wan_miniport")
        self.assertEqual(recovery_id_for_step("reboot_now"), "")
        self.assertEqual(recovery_id_for_step("check_client_health"), "")
        self.assertEqual(recovery_id_for_step("collect_support_pack"), "")
        self.assertEqual(recovery_id_for_step("collect_f5_logs"), "")
        self.assertEqual(recovery_id_for_step("flush_dns"), "flush_dns")


class TestSharedCommit(unittest.TestCase):
    def test_later_save_keeps_another_process_restriction(self) -> None:
        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=boot)
            state, result = commit_reboot_hold(
                {"launch_installer"},
                paths=[path],
                boot_time=boot,
            )
            self.assertTrue(result.ok)
            self.assertEqual(state.actions, {"netsh_reset", "launch_installer"})
            kept = load_reboot_hold(paths=[path], current_boot=boot)
            self.assertEqual(kept.actions, {"netsh_reset", "launch_installer"})

    def test_release_drops_only_this_process_ids(self) -> None:
        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold(
                {"netsh_reset", "reinstall_edge_client"},
                paths=[path],
                boot_time=boot,
            )
            state, result = commit_reboot_hold(
                set(),
                drop_ids={"reinstall_edge_client"},
                paths=[path],
                boot_time=boot,
            )
            self.assertTrue(result.ok)
            self.assertEqual(state.actions, {"netsh_reset"})

    def test_later_boot_discards_stale_local_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            state, result = commit_reboot_hold(
                {"netsh_reset"},
                paths=[path],
                boot_time=_boot(30),
                keep_local_on_clear=False,
            )
            self.assertTrue(result.ok)
            self.assertEqual(state.actions, set())
            self.assertFalse(path.exists())

    def test_new_change_after_reboot_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            state, result = commit_reboot_hold(
                {"repair_wan_miniport"},
                paths=[path],
                boot_time=_boot(30),
                keep_local_on_clear=True,
            )
            self.assertTrue(result.ok)
            self.assertEqual(state.actions, {"repair_wan_miniport"})


class TestGuardUsesSharedHold(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _close(self, win) -> None:
        win._release_recovery_run_lock()
        win._pending_recheck_symptom = ""
        win._thread = None
        win._worker = None
        win._diag_thread = None
        win._close_after_job = False
        win.close()

    def _window(self, paths: list[Path], boot: datetime):
        from app.main_window import MainWindow

        patchers = [
            mock.patch("app.reboot_hold.hold_files", return_value=paths),
            mock.patch("app.reboot_hold.query_windows_boot_time", return_value=boot),
            mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
        ]
        for patcher in patchers:
            patcher.start()
        self.addCleanup(lambda: [item.stop() for item in patchers])
        win = MainWindow()
        thread = win._startup_hold_worker_thread
        if thread is not None:
            thread.join(10)
        win._poll_startup_hold()
        return win

    def test_running_process_picks_up_a_newer_hold(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        from app.judgment import reboot_blocked_actions

        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            win = self._window([path], boot)
            try:
                with mock.patch.object(QMessageBox, "information"), mock.patch.object(QMessageBox, "warning"):
                    self.assertTrue(win._guard_before_worker(["remove_miniports"]))
                    self.assertFalse(path.exists())
                    win._release_recovery_run_lock()
                    save_reboot_hold(reboot_blocked_actions("netsh_reset"), paths=[path], boot_time=boot)
                    self.assertFalse(win._guard_before_worker(["remove_edge_client"]))
                    self.assertFalse(win._guard_before_worker(["remove_miniports"]))
                    self.assertFalse(win._guard_before_worker(["rescan_devices"]))
                    self.assertFalse(win._guard_before_worker(["reboot_now", "remove_edge_client"]))
                    self.assertTrue(win._guard_before_worker(["reboot_now"]))
                    self.assertTrue(win._guard_before_worker(["check_client_health"]))
                    self.assertTrue(win._guard_before_worker(["collect_support_pack", "collect_f5_logs"]))
                    self.assertTrue(win._guard_before_worker(["flush_dns"]))
                self.assertIn("netsh_reset", win._reboot_hold)
            finally:
                self._close(win)

    def test_other_account_reads_the_machine_file(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            machine = root / "ProgramData" / "F5_VPN_Troubleshoot" / "reboot_hold.json"
            user_b = root / "other-user" / "reboot_hold.json"
            save_reboot_hold({"netsh_reset", "reinstall_edge_client"}, paths=[machine], boot_time=boot)
            win = self._window([machine, user_b], boot)
            try:
                self.assertIn("netsh_reset", win._reboot_hold)
                self.assertIn("reinstall_edge_client", win._reboot_hold)
                self.assertFalse(user_b.exists())
                with mock.patch.object(QMessageBox, "information"):
                    self.assertFalse(win._guard_before_worker(["remove_edge_client"]))
                    self.assertTrue(win._guard_before_worker(["reboot_now"]))
                    self.assertTrue(win._guard_before_worker(["list_miniports", "collect_event_logs"]))
            finally:
                self._close(win)
