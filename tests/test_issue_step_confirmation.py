"""One-step confirmation uses an explicit Yes and never runs a real action."""

from unittest.mock import patch

from tests.qt_support import QtTestCase, application

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMessageBox

from app.dialogs import install_korean_buttons
from app.pages.issue_detail import IssueDetailPage
from app.workflows import IssueWorkflow, Step


class TestStepConfirmation(QtTestCase):
    def test_no_confirmation_required(self):
        page = IssueDetailPage()
        with patch.object(QMessageBox, "warning") as ask:
            self.assertTrue(page._confirm(Step("sample", "테스트")))
            ask.assert_not_called()

    def test_confirmed_step_only_emitted_on_yes(self):
        page = IssueDetailPage()
        step = Step("sample", "테스트", requires_confirm=True)
        page._issue = IssueWorkflow("example", "예시", "", "", [step])
        calls = []
        page.run_steps.connect(calls.append)
        button = QMessageBox.StandardButton
        for answer in (button.No, button.NoButton, button.Yes):
            with self.subTest(answer=answer), patch.object(QMessageBox, "warning", return_value=answer) as ask:
                calls.clear()
                page._on_run_one(0)
                ask.assert_called_once()
                self.assertEqual(ask.call_args.args[-1], button.No)
                self.assertEqual(calls, [[(0, step)]] if answer == button.Yes else [])

    def test_real_popup_keys_and_buttons(self):
        """The popup is really opened. Only the main button may send the request."""
        app = application()
        install_korean_buttons(app)
        page = IssueDetailPage()
        step = Step("sample", "테스트", requires_confirm=True)
        page._issue = IssueWorkflow("example", "예시", "", "", [step])
        calls = []
        page.run_steps.connect(calls.append)
        button = QMessageBox.StandardButton
        answers = {
            "enter": lambda box: QTest.keyClick(box, Qt.Key.Key_Return),
            "esc": lambda box: QTest.keyClick(box, Qt.Key.Key_Escape),
            "close": lambda box: box.close(),
            "cancel": lambda box: box.button(button.No).click(),
            "start": lambda box: box.button(button.Yes).click(),
        }
        for name, answer in answers.items():
            with self.subTest(answer=name):
                calls.clear()
                seen = []

                def reply(answer=answer, seen=seen):
                    box = app.activeModalWidget()
                    if not isinstance(box, QMessageBox):
                        return
                    seen.append((box.button(button.No).text(), box.button(button.Yes).text()))
                    # The question mark or the plain Windows picture must not come back.
                    self.assertTrue(box.property("popupStyled"))
                    answer(box)

                QTimer.singleShot(0, reply)
                page._on_run_one(0)
                self.assertEqual(seen, [("취소", "복구 시작")])
                self.assertEqual(calls, [[(0, step)]] if name == "start" else [])
