"""STEP 6-2-2 review — reboot-hold file safety and crash limits."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.diagnose import CheckResult, DiagnosisReport
from app.judgment import execution_allowed, reboot_blocked_actions
from app.reboot_hold import (
    SaveResult,
    execution_block_reason,
    hold_files,
    load_reboot_hold,
    save_reboot_hold,
)
from app.workflows import Step
from tests.qt_support import QtTestCase


def _boot(minutes: int = 0) -> datetime:
    return datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)


def _dns_report() -> DiagnosisReport:
    return DiagnosisReport(
        symptom_id="login_page_fail",
        symptom_title="login",
        results=[CheckResult("dns_vpn", "이름 조회", "suspect", "실패")],
    )


class TestHoldFileSafety(unittest.TestCase):
    def test_corrupt_json_and_bad_shape_are_not_treated_as_no_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "reboot_hold.json"
            for text in ("{", "", "[]", '{"actions": "netsh_reset"}', '{"actions": [1]}', '{"actions": ["not_a_real_action"]}'):
                path.write_text(text, encoding="utf-8")
                state = load_reboot_hold(root, current_boot=_boot())
                self.assertFalse(state.storage_ok, text)
                self.assertTrue(state.notice, text)
                reason = execution_block_reason(
                    diagnosis_current=True,
                    phase="idle",
                    action_id="reinstall_edge_client",
                    reboot_hold=state.actions,
                    storage_unverified=True,
                    storage_error=state.notice,
                )
                self.assertIn("확인", reason)
                self.assertEqual(
                    execution_block_reason(
                        diagnosis_current=True,
                        phase="idle",
                        action_id="flush_dns",
                        reboot_hold=set(),
                        storage_unverified=True,
                        storage_error=state.notice,
                    ),
                    "",
                )

    def test_legacy_hold_file_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = {"actions": ["reinstall_edge_client"], "boot_time": _boot().isoformat()}
            (root / "reboot_hold.json").write_text(json.dumps(payload), encoding="utf-8")
            state = load_reboot_hold(root, current_boot=_boot())
        self.assertTrue(state.storage_ok)
        self.assertEqual(state.actions, {"reinstall_edge_client"})

    def test_read_permission_error_keeps_the_limit_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"netsh_reset"}, root, boot_time=_boot())
            with mock.patch.object(Path, "open", side_effect=PermissionError(13, "Access is denied")):
                state = load_reboot_hold(root, current_boot=_boot())
        self.assertFalse(state.storage_ok)
        self.assertIn("읽지 못했습니다", state.notice)
        reason = execution_block_reason(
            diagnosis_current=True,
            phase="idle",
            action_id="run_sfc",
            reboot_hold=set(),
            storage_unverified=True,
            storage_error=state.notice,
        )
        self.assertIn("이 작업은 진행하지 않아요", reason)
        self.assertNotIn("읽지 못했습니다", reason)

    def test_save_failure_keeps_the_previous_file_and_does_not_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"repair_wan_miniport"}, root, boot_time=_boot())
            with mock.patch("app.reboot_hold.os.replace", side_effect=OSError(13, "Access is denied")):
                result = save_reboot_hold({"netsh_reset"}, root, boot_time=_boot())
            self.assertIsInstance(result, SaveResult)
            self.assertFalse(result.ok)
            self.assertIn("저장하지 못했습니다", result.error)
            state = load_reboot_hold(root, current_boot=_boot())
            self.assertTrue(state.storage_ok)
            self.assertEqual(state.actions, {"repair_wan_miniport"})
            self.assertFalse(any(path.name.endswith(".tmp") for path in root.iterdir()))

    def test_crash_during_save_does_not_replace_or_invent_a_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"launch_installer"}, root, boot_time=_boot())
            tmp_file = root / "reboot_hold.json.tmp"
            tmp_file.write_text("{broken", encoding="utf-8")
            state = load_reboot_hold(root, current_boot=_boot())
            self.assertEqual(state.actions, {"launch_installer"})
            self.assertTrue(state.storage_ok)
            (root / "reboot_hold.json").unlink()
            state = load_reboot_hold(root, current_boot=_boot())
            self.assertEqual(state.actions, set())
            self.assertTrue(state.storage_ok)

    def test_other_windows_account_sees_the_machine_hold(self) -> None:
        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            machine = base / "ProgramData"
            user_a = base / "userA"
            user_b = base / "userB"
            machine.mkdir()
            user_a.mkdir()
            user_b.mkdir()
            with mock.patch.dict(os.environ, {"PROGRAMDATA": str(machine), "F5_VPN_FAULT_SIM": ""}, clear=False):
                with mock.patch("app.reboot_hold.appdata_root", return_value=user_a):
                    saved = save_reboot_hold({"netsh_reset"}, boot_time=boot)
                self.assertTrue(saved.ok)
                with mock.patch("app.reboot_hold.appdata_root", return_value=user_b):
                    state = load_reboot_hold(current_boot=boot)
                    files = hold_files()
            self.assertIn("netsh_reset", state.actions)
            self.assertTrue(any("ProgramData" in str(path) for path in files))
            self.assertTrue((machine / "F5_VPN_Troubleshoot" / "reboot_hold.json").is_file())
            self.assertFalse((user_b / "reboot_hold.json").is_file())

    def test_fault_sim_does_not_use_programdata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp)
            with mock.patch.dict(os.environ, {"F5_VPN_FAULT_SIM": "1", "PROGRAMDATA": str(user)}, clear=False):
                with mock.patch("app.reboot_hold.appdata_root", return_value=user):
                    files = hold_files()
        self.assertEqual(files, [user / "reboot_hold.json"])


class TestRebootGuardWindow(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _close(self, win) -> None:
        win._pending_recheck_symptom = ""
        win._thread = None
        win._worker = None
        win._diag_thread = None
        win._close_after_job = False
        win.close()

    def _window(self, root: Path, boot: datetime | None):
        from app.main_window import MainWindow

        patchers = [
            mock.patch("app.reboot_hold.hold_files", return_value=[root / "reboot_hold.json"]),
            mock.patch("app.reboot_hold.query_windows_boot_time", return_value=boot),
            mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
        ]
        for patcher in patchers:
            patcher.start()
        self.addCleanup(lambda: [patcher.stop() for patcher in patchers])
        win = MainWindow()
        thread = win._startup_hold_worker_thread
        if thread is not None:
            thread.join(10)
        win._poll_startup_hold()
        return win

    def test_save_failure_does_not_start_the_change_or_crash(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp), _boot())
            try:
                with (
                    mock.patch(
                        "app.reboot_hold.save_reboot_hold",
                        return_value=SaveResult(False, "재부팅 제한을 저장하지 못했습니다."),
                    ),
                    mock.patch.object(QMessageBox, "warning") as warned,
                ):
                    started = win._start_worker([Step("netsh_reset", "네트워크 초기화")])
                    from PyQt6.QtWidgets import QApplication
                    import time

                    deadline = time.monotonic() + 30
                    while win._recovery_preparing and time.monotonic() < deadline:
                        QApplication.processEvents()
                        time.sleep(0.01)
                    QApplication.processEvents()
                self.assertTrue(started)
                self.assertFalse(win._recovery_preparing)
                self.assertIsNone(win._thread)
                self.assertTrue(warned.called)
                self.assertIn("저장하지 못했습니다", win._reboot_hold_notice)
            finally:
                self._close(win)

    def test_forced_exit_during_change_keeps_the_limit_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self._window(root, _boot())
            try:
                self.assertTrue(first._arm_reboot_guard(["netsh_reset"]))
            finally:
                self._close(first)
            second = self._window(root, _boot())
            try:
                self.assertIn("netsh_reset", second._reboot_hold)
                self.assertIn("launch_installer", second._reboot_hold)
                self.assertEqual(second._recovery_phase, "reboot_pending")
                notes = "\n".join(second._recovery_note_lines())
                self.assertIn("종료", notes)
                self.assertIn("자료 수집", notes)
            finally:
                self._close(second)

    def test_same_recovery_stays_blocked_across_symptom_change(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp), _boot())
            try:
                win._reboot_hold = reboot_blocked_actions("netsh_reset")
                win._recovery_phase = "reboot_pending"
                win._last_symptom_id = "not_running"
                win._prepare_diagnosis_session("login_page_fail", from_pending_recheck=False)
                self.assertIn("netsh_reset", win._reboot_hold)
                with (
                    mock.patch.object(win, "_ensure_user_info", return_value=True),
                    mock.patch.object(win, "_is_any_job_running", return_value=False),
                    mock.patch.object(win, "_start_worker") as started,
                    mock.patch.object(QMessageBox, "information"),
                ):
                    win._apply_user_fix("netsh_reset")
                started.assert_not_called()
            finally:
                self._close(win)

    def test_action_outside_the_hold_is_not_treated_as_independent(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        held = reboot_blocked_actions("netsh_reset")
        self.assertIn("netsh_reset", held)
        self.assertNotIn("run_sfc", held)
        self.assertNotIn("flush_dns", held)
        reason = execution_block_reason(
            diagnosis_current=True,
            phase="idle",
            action_id="run_sfc",
            reboot_hold=held,
            reboot_wait=True,
        )
        self.assertIn("자료 수집", reason)
        self.assertEqual(
            execution_block_reason(
                diagnosis_current=False,
                phase="reboot_pending",
                action_id="flush_dns",
                reboot_hold=held,
            ),
            "",
        )
        self.assertTrue(execution_allowed(_dns_report(), "flush_dns", reboot_hold=held)[0])
        install = DiagnosisReport(
            symptom_id="install_update_fail",
            symptom_title="설치",
            results=[
                CheckResult(
                    "install_presence",
                    "설치",
                    "pc_issue",
                    "미설치",
                    facts={"install_state": "absent"},
                )
            ],
        )
        self.assertFalse(execution_allowed(install, "flush_dns", reboot_hold=held)[0])

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp), _boot())
            try:
                win._reboot_hold = {"netsh_reset"}
                win._recovery_phase = "reboot_pending"
                win._last_report = _dns_report()
                with (
                    mock.patch.object(win, "_ensure_user_info", return_value=True),
                    mock.patch.object(win, "_is_any_job_running", return_value=False),
                    mock.patch.object(win, "_start_worker") as started,
                    mock.patch.object(QMessageBox, "information"),
                    mock.patch("app.pages.recovery_dialog.confirm_recovery", return_value=True) as asked,
                ):
                    win._apply_user_fix("run_sfc")
                    win._apply_user_fix("flush_dns")
                started.assert_called_once()
                asked.assert_called_once()
                self.assertEqual(started.call_args.args[0][0].action_id, "flush_dns")
            finally:
                self._close(win)

    def test_later_boot_clears_an_interrupted_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold(
                reboot_blocked_actions("netsh_reset"),
                root,
                boot_time=_boot(),
                pending_action="netsh_reset",
                pending_added=reboot_blocked_actions("netsh_reset"),
            )
            cleared = load_reboot_hold(root, current_boot=_boot(30))
            self.assertEqual(cleared.actions, set())
            self.assertTrue(cleared.storage_ok)
            self.assertFalse((root / "reboot_hold.json").exists())

    def test_boot_query_failure_keeps_the_limit_and_explains_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"netsh_reset"}, root, boot_time=_boot())
            state = load_reboot_hold(root, current_boot=None)
            self.assertEqual(state.actions, {"netsh_reset"})
            self.assertTrue(state.storage_ok)
            self.assertIn("부팅 시각", state.notice)
            win = self._window(root, None)
            try:
                self.assertIn("netsh_reset", win._reboot_hold)
                self.assertEqual(win._recovery_phase, "reboot_pending")
                notes = "\n".join(win._recovery_note_lines())
                self.assertIn("부팅 시각", notes)
                reason = execution_block_reason(
                    diagnosis_current=win._diagnosis_current,
                    phase=win._recovery_phase,
                    action_id="netsh_reset",
                    reboot_hold=win._reboot_hold,
                    reboot_wait=win._reboot_limits_active(),
                    storage_error=win._reboot_hold_notice,
                )
                self.assertNotIn("부팅 시각", reason)
                self.assertIn("다시 진행", reason)
                self.assertIn("PC를 다시 시작한 뒤에", reason)
            finally:
                self._close(win)

    def test_cancel_before_change_clears_the_guard_and_cancel_after_stays_distinct(self) -> None:
        from app.user_symptoms import RECOVERY_ACTIONS

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win = self._window(root, _boot())
            try:
                win._last_symptom_id = "not_running"
                win._last_report = _dns_report()
                win._active_log_target = "user_result"
                win._active_user_recovery = RECOVERY_ACTIONS["reinstall_edge_client"]
                self.assertTrue(win._arm_reboot_guard(["reinstall_edge_client"]))
                win._recovery_mutated = False
                win._on_finished_detail(False, "cancelled")
                self.assertIn("변경 전 취소", win._recovery_history)
                self.assertNotIn("reinstall_edge_client", win._reboot_hold)
                released = load_reboot_hold(root, current_boot=_boot())
                self.assertEqual(released.actions, set())

                win._recovery_history = []
                win._active_log_target = "user_result"
                win._active_user_recovery = RECOVERY_ACTIONS["reinstall_edge_client"]
                win._diagnosis_current = False
                self.assertTrue(win._arm_reboot_guard(["reinstall_edge_client"]))
                win._recovery_mutated = True
                win._on_finished_detail(False, "cancelled")
                self.assertNotIn("변경 전 취소", win._recovery_history)
                self.assertIn("reinstall_edge_client", win._exhausted_actions)
                self.assertNotIn("reinstall_edge_client", win._reboot_hold)
                self.assertEqual(win._recovery_phase, "post_check_pending")
            finally:
                self._close(win)

    def test_corrupt_file_is_explained_and_blocks_system_changes(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "reboot_hold.json").write_text("{", encoding="utf-8")
            win = self._window(root, _boot())
            try:
                self.assertTrue(win._reboot_storage_unverified)
                self.assertIn("손상", "\n".join(win._recovery_note_lines()))
                win._last_report = _dns_report()
                with (
                    mock.patch.object(win, "_ensure_user_info", return_value=True),
                    mock.patch.object(win, "_is_any_job_running", return_value=False),
                    mock.patch.object(win, "_start_worker") as started,
                    mock.patch.object(QMessageBox, "information"),
                    mock.patch("app.pages.recovery_dialog.confirm_recovery", return_value=True) as asked,
                ):
                    win._apply_user_fix("reinstall_edge_client")
                    win._apply_user_fix("flush_dns")
                started.assert_called_once()
                asked.assert_called_once()
                self.assertEqual(started.call_args.args[0][0].action_id, "flush_dns")
            finally:
                self._close(win)
