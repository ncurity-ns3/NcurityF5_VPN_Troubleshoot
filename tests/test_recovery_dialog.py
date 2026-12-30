"""Exercise the real dialog without starting any recovery operation."""

from __future__ import annotations

from tests.qt_support import QtTestCase, application

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog, QLabel

from app.pages.recovery_dialog import RecoveryDialog
from app.paths import resource_path
from app.user_symptoms import RECOVERY_ACTIONS, recovery_caution


class TestRecoveryDialog(QtTestCase):
    def _open(self, action="repair_wan_miniport", state="disconnected"):
        spec = RECOVERY_ACTIONS[action]
        dialog = RecoveryDialog(None, spec, recovery_caution(spec, state))
        dialog.show()
        application().processEvents()
        return dialog

    def test_application_icon_includes_small_and_large_sizes(self):
        icon = QIcon(str(resource_path("branding", "app_icon.ico")))
        sizes = {s.width() for s in icon.availableSizes() if s.width() == s.height()}
        self.assertTrue({16, 20, 24, 32, 40, 48, 64, 128, 256}.issubset(sizes))
        self.assertFalse(QIcon(str(resource_path("branding", "app_icon.png"))).isNull())

    def test_existing_descriptions_and_vpn_cautions_are_preserved(self):
        for spec in RECOVERY_ACTIONS.values():
            if not spec.asks_before_run:
                continue
            for state in ("connected", "disconnected", "unknown"):
                with self.subTest(action=spec.id, state=state):
                    dialog = self._open(spec.id, state)
                    labels = [w.text().replace("\n", " ") for w in dialog.findChildren(QLabel)]
                    self.assertIn(spec.title, labels)
                    self.assertIn(spec.description, labels)
                    caution = recovery_caution(spec, state)
                    if caution:
                        self.assertIn(caution, labels)
                    self.assertTrue(dialog.cancel_button.isDefault())
                    self.assertFalse(dialog.start_button.isDefault())
                    self.assertEqual(dialog.cancel_button.text(), "취소")
                    expected = "설치 시작" if "설치" in spec.title else "복구 시작"
                    self.assertEqual(dialog.start_button.text(), expected)
                    dialog.close()

    def test_enter_escape_close_and_cancel_reject(self):
        for action in ("enter", "escape", "close", "cancel"):
            with self.subTest(action=action):
                dialog = self._open()
                if action == "enter":
                    QTest.keyClick(dialog, Qt.Key.Key_Return)
                elif action == "escape":
                    QTest.keyClick(dialog, Qt.Key.Key_Escape)
                elif action == "close":
                    dialog.close()
                else:
                    QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_explicit_start_accepts(self):
        dialog = self._open()
        QTest.mouseClick(dialog.start_button, Qt.MouseButton.LeftButton)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
