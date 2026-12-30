"""The five ways saving the support data can end, seen through the real window.

Collectors are mocked and every file stays in a temporary folder.
"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QDialog, QMessageBox

from app import actions, collect_session, diagnose, main_window, user_info
from tests.qt_support import QtTestCase, application
from tests.support_paths import isolated_f5_paths
from tests.test_support_pack_masking import COLLECTORS

FOLDER_NOTICE = "민감한 정보가 남아 있을 수 있으니 폴더 전체를 보내지 말고 담당자에게 필요한 파일을 문의해 주세요."
HAND_OVER = "전달해 주세요"


class SupportPackOutcomeTests(QtTestCase):
    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.use = stack.enter_context
        self.paths = self.use(isolated_f5_paths())
        self.use(patch.object(user_info, "_cached", None))
        self.use(patch("app.actions.os.startfile", create=True))
        self.use(patch("app.actions.open_workdir"))
        self.collectors = {
            name: self.use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))
            for name in COLLECTORS
        }
        self.use(patch.object(main_window.MainWindow, "_start_health_check", lambda _self: None))
        self.use(patch.object(QDialog, "exec", lambda _self: QDialog.DialogCode.Accepted))
        self.notices: list[tuple[str, str]] = []
        for kind in ("information", "warning"):
            self.use(patch.object(QMessageBox, kind, self._notice))
        self.win = main_window.MainWindow()
        self.wait(lambda: not self.win._startup_hold_pending)
        self.win._last_report = diagnose.DiagnosisReport(
            "slow", "속도", results=[diagnose.CheckResult("dns_vpn", "이름", "ok", "정상")]
        )
        self.win.user_result.show_report(self.win._last_report)
        self.win.show()

    def _notice(self, _parent, title, text, *_args):
        # The path may wrap after each folder. Compare it as the user reads it.
        self.notices.append((title, text.replace("\u200b", "")))
        return QMessageBox.StandardButton.Ok

    def wait(self, condition) -> None:
        deadline = time.monotonic() + 20
        while not condition() and time.monotonic() < deadline:
            application().processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def save(self, during=None) -> tuple[str, str]:
        """Run the save from the button to the notice. Returns the one notice shown."""
        self.notices.clear()
        self.win._save_last_report()
        if during:
            during()
        self.wait(lambda: self.win._pack_thread is None)
        self.assertEqual(len(self.notices), 1, self.notices)
        return self.notices[0]

    def save_with(self, result) -> tuple[str, str]:
        with patch.object(actions, "collect_support_pack", side_effect=result):
            return self.save()

    def panel(self) -> str:
        page = self.win.user_result
        self.assertTrue(page.progress_panel.isVisible())
        parts = (page.progress_title, page.progress_step, page.progress_hint)
        return "\n".join(label.text() for label in parts if label.isVisible()).replace("\u200b", "")

    def stop(self) -> None:
        self.win._pack_worker.request_cancel()

    def zips(self) -> list:
        return list(self.paths.diagnosis_results.glob("*.zip"))

    def assert_cancelled(self, notice) -> None:
        title, text = notice
        self.assertEqual(title, "기술지원 자료 수집 중지")
        self.assertIn("중지되었어요", text)
        shown = "\n".join((title, text, self.panel(), self.win.statusBar().currentMessage()))
        for word in ("cancelled", "저장 위치", "전달", "저장하지 못", "실패", "문의"):
            self.assertNotIn(word, shown)
        self.assertIn("수집 중지", self.panel())
        self.assertEqual(self.zips(), [])

    # ----- saved, partly saved, folder only, failed -----
    def test_saved(self) -> None:
        title, text = self.save()
        self.assertEqual(title, "기술지원 자료 저장 완료")
        self.assertEqual(len(self.zips()), 1)
        self.assertIn(str(self.zips()[0]), text)
        self.assertIn(HAND_OVER, text)
        self.assertIn("수집 완료", self.panel())

    def test_partly_saved(self) -> None:
        self.collectors["collect_reliability"].return_value = actions.ActionResult(False, "", status_code="failed")
        title, text = self.save()
        self.assertEqual(title, "기술지원 자료 일부 저장")
        self.assertIn(str(self.zips()[0]), text)
        for shown in (text, self.panel()):
            self.assertIn("ZIP", shown)
            self.assertIn("빠졌을 수 있다고", shown)
            self.assertNotIn("저장된 자료가 있다면", shown)

    def test_folder_left_without_a_zip(self) -> None:
        with patch("app.collect_session.rewrite_zip_member", return_value=False):
            title, text = self.save()
        self.assertEqual(title, "기술지원 자료 저장 확인 필요")
        self.assertIn("저장 위치: ", text)
        self.assertIn("저장 확인 필요", self.panel())
        for shown in (text, self.panel()):
            self.assertIn(FOLDER_NOTICE, shown)
            self.assertNotIn("전달", shown)

    def test_failed(self) -> None:
        def broken(*_args, **_kwargs):
            raise OSError("디스크 오류")

        title, text = self.save_with(broken)
        self.assertEqual(title, "저장 실패")
        self.assertIn("저장하지 못했어요", text)
        self.assertNotIn("전달", text)
        self.assertIn("수집 실패", self.panel())
        self.assertNotIn("전달", self.panel())

    # ----- stopped by the user -----
    def test_stop_button(self) -> None:
        entered = threading.Event()

        def slow(_log):
            entered.set()
            deadline = time.monotonic() + 10
            while not self.win._pack_worker._cancel and time.monotonic() < deadline:
                time.sleep(0.005)
            return actions.ActionResult(True, "")

        self.collectors["collect_client_info"].side_effect = slow

        def click() -> None:
            self.wait(entered.is_set)
            self.win.user_result.progress_cancel.click()

        self.assert_cancelled(self.save(click))
        self.collectors["collect_reliability"].assert_not_called()

    def test_stop_before_the_first_collector(self) -> None:
        real = diagnose.save_diagnosis_report

        def save_then_stop(*args):
            self.stop()
            return real(*args)

        with patch.object(diagnose, "save_diagnosis_report", side_effect=save_then_stop):
            self.assert_cancelled(self.save())
        self.collectors["collect_client_info"].assert_not_called()

    def test_stop_during_the_last_collector(self) -> None:
        def stop(_log):
            self.stop()
            return actions.ActionResult(True, "")

        for name in ("collect_filtered_events", "analyze_f5_logs"):
            self.collectors[name].side_effect = stop
        self.assert_cancelled(self.save())

    def test_stop_while_writing_the_zip(self) -> None:
        real = actions._masked_pack_bytes

        def stop(*args):
            self.stop()
            return real(*args)

        with patch.object(actions, "_masked_pack_bytes", side_effect=stop):
            self.assert_cancelled(self.save())

    def test_error_after_the_stop_request_is_still_a_stop(self) -> None:
        def broken(*_args, **_kwargs):
            self.stop()
            raise OSError("디스크 오류")

        self.assert_cancelled(self.save_with(broken))

    def test_stop_request_after_the_zip_is_complete_reports_the_saved_file(self) -> None:
        real = collect_session.should_cleanup_work_after_pack

        def stop(**kwargs):
            self.stop()
            return real(**kwargs)

        with patch.object(collect_session, "should_cleanup_work_after_pack", side_effect=stop):
            title, text = self.save()
        self.assertEqual(title, "기술지원 자료 저장 완료")
        self.assertIn(str(self.zips()[0]), text)
        self.assertIn("수집 완료", self.panel())

    def test_next_run_does_not_keep_the_stopped_state(self) -> None:
        def stop(_log):
            self.stop()
            return actions.ActionResult(True, "")

        self.collectors["collect_client_info"].side_effect = stop
        self.assert_cancelled(self.save())
        self.collectors["collect_client_info"].side_effect = None
        title, _text = self.save()
        self.assertEqual(title, "기술지원 자료 저장 완료")
        self.assertIn(self.zips()[0].name, self.panel())


class ZipReplaceTests(unittest.TestCase):
    def _rewrite(self, refusals: int) -> tuple[bool, bytes, list[str], int]:
        import zipfile

        from app import collect_session

        real = Path.replace
        calls = []

        def replace(source, target):
            calls.append(target)
            if len(calls) <= refusals:
                raise PermissionError(13, "access denied")
            return real(source, target)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pack.zip"
            with zipfile.ZipFile(path, "w") as pack:
                pack.writestr("a.json", b"old")
                pack.writestr("b.txt", b"keep")
            with patch.object(Path, "replace", replace), patch.object(collect_session.time, "sleep"):
                ok = collect_session.rewrite_zip_member(path, "a.json", b"new")
            with zipfile.ZipFile(path) as pack:
                self.assertEqual(pack.read("b.txt"), b"keep")
                return ok, pack.read("a.json"), sorted(p.name for p in Path(folder).iterdir()), len(calls)

    def test_brief_lock_does_not_spoil_a_good_zip(self) -> None:
        self.assertEqual(self._rewrite(2), (True, b"new", ["pack.zip"], 3))

    def test_lasting_lock_is_still_reported(self) -> None:
        self.assertEqual(self._rewrite(99), (False, b"old", ["pack.zip"], 5))


class LongPathTests(QtTestCase):
    def test_long_location_is_not_cut_off(self) -> None:
        from PyQt6.QtWidgets import QLabel

        from app.dialogs import install_korean_buttons, wrap_path
        from app.pages.user_result import UserResultPage

        install_korean_buttons(application())
        path = "C:\\Users\\" + "\\".join(["long_folder_name"] * 12) + "\\end.zip"
        self.assertEqual(wrap_path(path).replace("\u200b", ""), path)
        box = QMessageBox(QMessageBox.Icon.Information, "저장", f"저장 위치: {wrap_path(path)}")
        box.show()
        body = box.findChild(QLabel, "qt_msgbox_informativelabel")
        self.assertLessEqual(body.minimumSizeHint().width(), body.width())
        self.assertLess(box.width(), 640)
        box.close()

        page = UserResultPage()
        page.show_saved_location(path)
        self.assertLess(page.progress_step.minimumSizeHint().width(), 300)

    def test_copied_location_is_a_usable_path(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QLabel

        from app.dialogs import install_korean_buttons, wrap_path

        app = application()
        install_korean_buttons(app)
        path = "C:\\Users\\me\\result\\pack.zip"
        box = QMessageBox(QMessageBox.Icon.Information, "저장", f"저장 위치: {wrap_path(path)}")
        box.show()
        body = box.findChild(QLabel, "qt_msgbox_informativelabel")
        body.setSelection(0, len(body.text()))
        # The offscreen platform never reports clipboard ownership, so the test states it.
        for target in (box, body):
            app.clipboard().setText("")
            with patch("app.dialogs._copied_here", return_value=True):
                QTest.keyClick(target, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                app.processEvents()
            self.assertIn(path, app.clipboard().text())
        with patch("app.dialogs._copied_here", return_value=False):
            app.clipboard().setText(wrap_path(path))
            app.processEvents()
        self.assertEqual(app.clipboard().text(), wrap_path(path), "text from another program must stay as is")
        box.close()


class CollectLogsGuidanceTests(unittest.TestCase):
    def test_partial_collection_does_not_ask_for_the_folder(self) -> None:
        from app.pages.user_result import post_recovery_message

        _title, body = post_recovery_message(symptom_id="slow", action_id="collect_logs", outcome="partial")
        self.assertIn("폴더 전체를 보내지 말고", body)
        self.assertNotIn("전달", body)


if __name__ == "__main__":
    unittest.main()
