"""Guide controls use existing file actions. No real files are opened."""

from unittest.mock import patch

from tests.qt_support import QtTestCase, application
from tests.support_paths import isolated_f5_paths

from PyQt6.QtWidgets import QLabel, QPushButton

from app import APP_NAME, __version__, actions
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
        self.assertFalse(any(q.isChecked() for q in questions))
        for button in questions:
            button.click()
            app.processEvents()
            app.processEvents()
            self.assertEqual([q for q in questions if q.isChecked()], [button])
            self.assertGreater(button.parentWidget().height(), button.height() + 2)
            self.assertTrue(page.scroll.viewport().rect().contains(
                button.mapTo(page.scroll.viewport(), button.rect().center())
            ))
            self.assertEqual(page.scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(page.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(page.scroll.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(page.scroll.widget().width(), page.scroll.viewport().width())
        for button in (page.folder, page.pdf):
            self.assertTrue(button.isVisible())
            self.assertTrue(page.rect().contains(button.geometry()))
        labels = " ".join(label.text() for label in page.findChildren(QLabel))
        for value in ("발견된 문제 해결하기", "기술지원 자료 저장", "VPN 연결", "비밀번호", "진단 결과", "진행 중인 점검이 있으면", "속도 문제"):
            self.assertIn(value, labels)
        for text in ("비밀번호", "복구가 끝날 때까지", "폴더 전체를 보내지", "원본 이벤트"):
            self.assertIn(text, labels)
        questions[-1].click()
        self.assertFalse(any(q.isChecked() for q in questions))

    def test_publisher_and_version_survive_status_messages(self):
        from app.main_window import MainWindow

        with (
            isolated_f5_paths(),
            patch.object(MainWindow, "_start_loaded_reboot_hold", lambda self: None),
            patch.object(MainWindow, "_start_health_check", lambda self: None),
            patch("app.main_window.is_process_elevated", return_value=True),
        ):
            win = MainWindow()
            win.show()
            self.assertEqual(win.windowTitle(), APP_NAME)
            bar = win.statusBar()
            publisher = bar.findChild(QLabel, "publisherVersion")
            self.assertIsNotNone(publisher)
            self.assertIn("(주)엔큐리티", publisher.text())
            self.assertIn(f"v{__version__}", publisher.text())
            for width, page in ((1100, "home"), (820, "guide")):
                win.resize(width, 650)
                win._goto(page)
                for message in ("점검 중", "저장 위치 " + "test/" * 100, ""):
                    bar.showMessage(message)
                    application().processEvents()
                    self.assertEqual(bar.currentMessage(), message)
                    self.assertTrue(publisher.isVisible())
                    self.assertGreaterEqual(publisher.width(), publisher.sizeHint().width())
                    self.assertTrue(bar.rect().contains(publisher.geometry()))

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
