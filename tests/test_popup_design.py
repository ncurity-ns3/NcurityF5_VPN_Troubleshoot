"""Every popup has the same look, and its answer, default button and keys are unchanged."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

from tests.qt_support import QtTestCase, application

from PyQt6.QtCore import QRect, Qt, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QScrollArea

from app.pages.recovery_dialog import RecoveryDialog
from app.paths import resource_path
from app.theme import apply_theme
from app.user_symptoms import RECOVERY_ACTIONS, recovery_caution

YES = QMessageBox.StandardButton.Yes
NO = QMessageBox.StandardButton.No


class PopupDesignTests(QtTestCase):
    def setUp(self):
        super().setUp()
        app = application()
        before = app.styleSheet(), app.windowIcon()
        self.addCleanup(app.setWindowIcon, before[1])
        self.addCleanup(app.setStyleSheet, before[0])
        apply_theme(app)
        app.setWindowIcon(QIcon(str(resource_path("branding", "app_icon.ico"))))

    def ask(self, show, act):
        """Open a real message box, inspect it, then answer it with act(box)."""
        seen = {}

        def step():
            box = application().activeModalWidget()
            if box is None:
                QTimer.singleShot(20, step)
                return
            body = box.findChild(QLabel, "qt_msgbox_informativelabel")
            buttons = [b for b in box.findChildren(QPushButton) if b.isVisible()]
            buttons.sort(key=lambda b: b.mapTo(box, b.rect().topLeft()).x())
            seen.update(
                icon=box.icon(),
                has_picture=not box.iconPixmap().isNull(),
                heading=box.text(),
                body=body.text(),
                format=body.textFormat(),
                complete=body.height() >= body.heightForWidth(body.width()),
                buttons=[b.text() for b in buttons],
                roles=[b.property("role") for b in buttons],
                default=[b.text() for b in buttons if b.isDefault()],
            )
            act(box)

        QTimer.singleShot(0, step)
        seen["answer"] = show()
        return seen

    def test_question_keeps_its_answers_and_cancel_default(self):
        def show():
            return QMessageBox.question(None, "새로 시작", "모두 지워져요.\n다시 시작할까요?", YES | NO, NO)

        for name, act, answer in (
            ("enter", lambda box: QTest.keyClick(box, Qt.Key.Key_Return), NO),
            ("escape", lambda box: QTest.keyClick(box, Qt.Key.Key_Escape), NO),
            ("close", lambda box: box.close(), NO),
            ("no", lambda box: box.button(NO).click(), NO),
            ("yes", lambda box: box.button(YES).click(), YES),
        ):
            with self.subTest(action=name):
                seen = self.ask(show, act)
                self.assertEqual(seen["answer"], answer)
                self.assertEqual(seen["icon"], QMessageBox.Icon.NoIcon)
                self.assertTrue(seen["has_picture"])
                self.assertEqual((seen["heading"], seen["body"]), ("새로 시작", "모두 지워져요.\n다시 시작할까요?"))
                self.assertEqual(seen["buttons"], ["취소", "새로 시작"])
                self.assertEqual(seen["roles"], [None, "primary"])
                self.assertEqual(seen["default"], ["취소"])

    def test_risk_question_shows_the_task_and_the_whole_warning(self):
        text = "네트워크 초기화\n\n작업 영향도\n" + "설정이 바뀔 수 있습니다. " * 20 + "\n\n계속할까요?"
        seen = self.ask(lambda: QMessageBox.warning(None, "실행 확인", text, YES | NO, NO), lambda box: box.close())
        self.assertEqual(seen["answer"], NO)
        self.assertEqual(seen["heading"] + "\n\n" + seen["body"], text)
        self.assertTrue(seen["complete"])
        self.assertEqual(seen["buttons"], ["취소", "복구 시작"])
        self.assertEqual(seen["default"], ["취소"])

    def test_notice_has_no_default_icon_and_shows_plain_text(self):
        for show in (QMessageBox.information, QMessageBox.warning, QMessageBox.critical):
            with self.subTest(kind=show.__name__):
                seen = self.ask(lambda: show(None, "안내", "<b>저장 위치</b>: C:\\a\\b"), lambda box: box.close())
                self.assertEqual(seen["icon"], QMessageBox.Icon.NoIcon)
                self.assertTrue(seen["has_picture"])
                self.assertEqual(seen["body"], "<b>저장 위치</b>: C:\\a\\b")
                self.assertEqual(seen["format"], Qt.TextFormat.PlainText)
                self.assertEqual(seen["buttons"], ["확인"])

    def _recovery(self, action="repair_wan_miniport"):
        spec = RECOVERY_ACTIONS[action]
        return RecoveryDialog(None, spec, recovery_caution(spec, "unknown"))

    def test_enter_starts_only_after_moving_to_the_start_button(self):
        for moved, result in ((False, QDialog.DialogCode.Rejected), (True, QDialog.DialogCode.Accepted)):
            with self.subTest(moved=moved):
                dialog = self._recovery()
                dialog.show()
                dialog.activateWindow()
                QTest.qWait(20)
                self.assertTrue(dialog.cancel_button.isDefault())
                target = dialog.cancel_button
                if moved:
                    dialog.start_button.setFocus(Qt.FocusReason.TabFocusReason)
                    target = dialog.start_button
                QTest.keyClick(target, Qt.Key.Key_Return)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(dialog.result(), result)

    def test_buttons_stay_on_a_very_small_screen(self):
        screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 640, 300), devicePixelRatio=lambda: 2.0)
        with mock.patch.object(RecoveryDialog, "screen", lambda _self: screen):
            dialog = self._recovery("netsh_reset")
        dialog.show()
        application().processEvents()
        self.assertLessEqual(dialog.height(), 300)
        self.assertEqual(len(dialog.findChildren(QScrollArea)), 1)
        for button in (dialog.cancel_button, dialog.start_button):
            self.assertLessEqual(button.geometry().bottom(), dialog.height())
        dialog.close()
