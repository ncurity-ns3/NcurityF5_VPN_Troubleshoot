"""Restarting the VPN program and clearing DNS data ask first, on both screens.

The question must not change which recovery is recommended. Nothing is executed.
"""

from __future__ import annotations

import dataclasses
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog, QLabel, QMessageBox

from app import main_window, user_symptoms
from app.diagnose import CheckResult, DiagnosisReport
from app.dialogs import install_korean_buttons
from app.judgment import judge
from app.user_symptoms import RECOVERY_ACTIONS, SYMPTOMS
from app.workflows import TOOL_SECTIONS
from tests.qt_support import QtTestCase, application

TARGETS = ("restart_f5_processes", "flush_dns")


class ConfirmBeforeRunTests(QtTestCase):
    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        use(patch.object(main_window.MainWindow, "_start_health_check", lambda _self: None))
        use(patch.object(main_window.MainWindow, "_ensure_user_info", return_value=True))
        use(patch.object(main_window.MainWindow, "_is_any_job_running", return_value=False))
        self.started = use(patch.object(main_window.MainWindow, "_start_worker", return_value=True))
        use(patch("app.reboot_hold.execution_block_reason", return_value=""))
        use(patch("app.judgment.execution_allowed", return_value=(True, "")))
        install_korean_buttons(application())
        self.win = main_window.MainWindow()
        self.win._last_report = DiagnosisReport("login_page_fail", "로그인", results=[])

    def ask(self, run, answer) -> list[str]:
        """Run with the real popup and answer it. Returns the texts of the popup."""
        seen: list[str] = []

        def reply() -> None:
            box = application().activeModalWidget()
            if not isinstance(box, QDialog):
                return
            seen.extend(label.text() for label in box.findChildren(QLabel) if label.text())
            answer(box)

        QTimer.singleShot(0, reply)
        run()
        return seen

    def check(self, run, start, cancel, action_id) -> None:
        answers = {
            "enter": lambda box: QTest.keyClick(box, Qt.Key.Key_Return),
            "esc": lambda box: QTest.keyClick(box, Qt.Key.Key_Escape),
            "close": lambda box: box.close(),
            "cancel": cancel,
            "start": start,
        }
        for name, answer in answers.items():
            with self.subTest(action=action_id, answer=name):
                self.started.reset_mock()
                seen = self.ask(run, answer)
                self.assertTrue(seen, "확인창이 열리지 않음")
                self.assertEqual(self.started.call_count, 1 if name == "start" else 0)
                if name == "start":
                    steps = self.started.call_args.args[0]
                    self.assertEqual([step.action_id for step in steps], [action_id])

    def test_user_recovery(self) -> None:
        for action_id in TARGETS:
            self.check(
                lambda action_id=action_id: self.win._apply_user_fix(action_id),
                lambda box: box.start_button.click(),
                lambda box: box.cancel_button.click(),
                action_id,
            )
            self.win.user_result.clear_recovery_progress()

    def test_support_tools(self) -> None:
        button = QMessageBox.StandardButton
        steps = {step.action_id: step for section in TOOL_SECTIONS for step in section.steps}
        for action_id in TARGETS:
            self.check(
                lambda step=steps[action_id]: self.win.tools._run(step),
                lambda box: box.button(button.Yes).click(),
                lambda box: box.button(button.No).click(),
                action_id,
            )

    def test_popup_explains_the_task(self) -> None:
        for action_id, word in (("restart_f5_processes", "연결이 잠시 끊어질 수 있어요"), ("flush_dns", "끊기지 않아요")):
            seen = self.ask(lambda action_id=action_id: self.win._apply_user_fix(action_id), lambda box: box.close())
            text = "\n".join(seen)
            self.assertIn(RECOVERY_ACTIONS[action_id].title, text)
            self.assertIn(word, text)
        steps = {step.action_id: step for section in TOOL_SECTIONS for step in section.steps}
        for action_id in TARGETS:
            seen = self.ask(lambda step=steps[action_id]: self.win.tools._run(step), lambda box: box.close())
            self.assertIn(steps[action_id].title, seen)
            self.assertIn("작업 영향도", "\n".join(seen))


class RecommendationUnchangedTests(unittest.TestCase):
    """requires_confirm is also a rule for recommending, so it stays off for these two."""

    def _advice(self) -> dict:
        found = {}
        for symptom in SYMPTOMS:
            for check_id in symptom.recommended_map:
                for status in ("pc_issue", "suspect", "unknown", "needs_admin", "ok"):
                    result = CheckResult(check_id, check_id, status, "상태", facts={"cache_corrupt": "yes"})
                    case = judge(DiagnosisReport(symptom.id, symptom.title, results=[result]))
                    found[symptom.id, check_id, status] = [item.action_id for item in case.advice]
        return found

    def test_asking_first_does_not_change_the_advice(self) -> None:
        now = self._advice()
        plain = {
            key: dataclasses.replace(spec, confirm_before_run=False) for key, spec in RECOVERY_ACTIONS.items()
        }
        with patch.dict(user_symptoms.RECOVERY_ACTIONS, plain):
            self.assertEqual(self._advice(), now)
        suspects = [key for key, ids in now.items() if key[2] == "suspect" and "flush_dns" in ids]
        self.assertTrue(suspects)

        # The simple change would have removed the DNS advice. This keeps the test meaningful.
        naive = {
            key: dataclasses.replace(spec, requires_confirm=True) if key in TARGETS else spec
            for key, spec in RECOVERY_ACTIONS.items()
        }
        with patch.dict(user_symptoms.RECOVERY_ACTIONS, naive):
            self.assertNotEqual(self._advice(), now)

    def test_only_the_question_was_added(self) -> None:
        for action_id in TARGETS:
            spec = RECOVERY_ACTIONS[action_id]
            self.assertFalse(spec.requires_confirm)
            self.assertTrue(spec.asks_before_run)
        self.assertFalse(RECOVERY_ACTIONS["collect_logs"].asks_before_run)


if __name__ == "__main__":
    unittest.main()
