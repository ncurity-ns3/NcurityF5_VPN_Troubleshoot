"""Guide controls use existing file actions. No real files are opened."""

from unittest.mock import patch

from tests.qt_support import QtTestCase, application

from PyQt6.QtWidgets import QLabel, QPushButton

from app import actions
from app.pages.guide_page import GuidePage


class GuidePageTests(QtTestCase):
    def test_small_window_and_faq(self):
        page = GuidePage()
        page.resize(490, 465)
        page.show()
        app = application()
        app.processEvents()
        questions = [b for b in page.findChildren(QPushButton) if b.isCheckable()]
        self.assertEqual(len(questions), 4)
        for button in questions:
            button.click()
            app.processEvents()
            self.assertTrue(button.isChecked())
        self.assertGreater(page.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(page.scroll.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(page.scroll.widget().width(), page.scroll.viewport().width())
        for button in (page.folder, page.pdf):
            self.assertTrue(button.isVisible())
            self.assertTrue(page.rect().contains(button.geometry()))
        labels = " ".join(label.text() for label in page.findChildren(QLabel))
        for value in ("발견된 문제 해결하기", "기술지원 자료 저장", "VPN 연결", "비밀번호", "진단 결과", "진행 중인 점검이 있으면", "속도 문제"):
            self.assertIn(value, labels)
        for button in questions:
            button.click()
            self.assertFalse(button.isChecked())

    def test_file_actions_and_error(self):
        page = GuidePage()
        with (
            patch.object(actions, "open_guide_pdf", return_value=actions.ActionResult(True)) as pdf,
            patch.object(actions, "open_workdir", return_value=actions.ActionResult(True)) as folder,
        ):
            page.pdf.click()
            pdf.assert_called_once()
            page.folder.click()
            folder.assert_called_once()
            self.assertTrue(page.open_error.isHidden())
            pdf.return_value = actions.ActionResult(False, "missing")
            page.pdf.click()
            self.assertFalse(page.open_error.isHidden())
            self.assertIn("PDF", page.open_error.text())
            folder.side_effect = OSError("test only")
            page.folder.click()
            self.assertIn("결과 폴더", page.open_error.text())
            pdf.return_value = actions.ActionResult(True)
            page.pdf.click()
            self.assertTrue(page.open_error.isHidden())
