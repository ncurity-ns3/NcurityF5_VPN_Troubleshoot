"""STEP 5 — user-facing flow, symptom mapping, storage safety leftovers."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.main_window import NAV_ITEMS
from app.user_symptoms import FULL_SCAN, SYMPTOMS, get_symptom


class TestNavAndSymptoms(unittest.TestCase):
    def test_five_menus_renamed(self) -> None:
        labels = [label for label, _ in NAV_ITEMS]
        self.assertEqual(
            labels,
            ["홈", "사용자 정보", "VPN 문제 해결", "기술지원 도구", "이용 가이드"],
        )

    def test_symptom_ids_and_checks_preserved(self) -> None:
        expected_ids = {
            "install_update_fail",
            "not_running",
            "stuck_initializing",
            "auth_fail",
            "endpoint_check",
            "browser_vpn",
            "no_internet_after",
            "no_internal",
            "disconnect_reconnect",
            "slow",
            "post_disconnect_net",
            "other_error",
        }
        self.assertEqual({s.id for s in SYMPTOMS}, expected_ids)
        for s in SYMPTOMS:
            self.assertTrue(s.check_ids, s.id)
            prev = get_symptom(s.id)
            self.assertIsNotNone(prev)
            self.assertEqual(prev.check_ids, s.check_ids)  # type: ignore[union-attr]

    def test_user_facing_titles(self) -> None:
        self.assertIn("설치 또는 업데이트", get_symptom("install_update_fail").title)  # type: ignore[union-attr]
        self.assertIn("실행되지", get_symptom("not_running").title)  # type: ignore[union-attr]
        self.assertIn("모르겠어요", get_symptom("other_error").title)  # type: ignore[union-attr]
        self.assertIn("자동 복구 없음", FULL_SCAN.hint)

    def test_full_scan_is_read_only_hint(self) -> None:
        self.assertIn("읽기 전용", FULL_SCAN.hint)
        self.assertIn("자동 복구 없음", FULL_SCAN.hint)
        self.assertTrue(FULL_SCAN.check_ids)


class TestStorageSafetyLeftovers(unittest.TestCase):
    def test_end_session_preserves_on_cancel(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            schedule_work_cleanup,
            session_work_dir,
        )
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            begin_collection_session()
            work = session_work_dir()
            assert work is not None
            (work / "keep.txt").write_text("x", encoding="utf-8")
            zpath = iso.diagnosis_results / "ok.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("00_Summary/diagnosis_result.json", '{"zip_saved_ok": true}')
                zf.writestr("00_Summary/diagnosis_summary.html", "<html/>")
                zf.writestr("keep.txt", "x")
            schedule_work_cleanup(
                work,
                zip_path=zpath,
                expected_relpaths={
                    "00_Summary/diagnosis_result.json",
                    "00_Summary/diagnosis_summary.html",
                    "keep.txt",
                },
            )
            end_collection_session(was_cancelled=True)
            self.assertTrue((work / "keep.txt").is_file())

    def test_end_session_preserves_new_files(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            schedule_work_cleanup,
            session_work_dir,
        )
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            begin_collection_session()
            work = session_work_dir()
            assert work is not None
            (work / "old.txt").write_text("a", encoding="utf-8")
            zpath = iso.diagnosis_results / "ok2.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("00_Summary/diagnosis_result.json", '{"zip_saved_ok": true}')
                zf.writestr("00_Summary/diagnosis_summary.html", "<html/>")
                zf.writestr("old.txt", "a")
            schedule_work_cleanup(
                work,
                zip_path=zpath,
                expected_relpaths={
                    "00_Summary/diagnosis_result.json",
                    "00_Summary/diagnosis_summary.html",
                    "old.txt",
                },
            )
            (work / "new_after_zip.txt").write_text("b", encoding="utf-8")
            end_collection_session(was_cancelled=False)
            self.assertTrue((work / "old.txt").is_file())
            self.assertTrue((work / "new_after_zip.txt").is_file())

    def test_walk_failure_notes_block_cleanup_flag(self) -> None:
        """copy_failures from walk failure notes must prevent cleanup."""
        from app.collect_session import should_cleanup_work_after_pack
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            zpath = iso.diagnosis_results / "partial.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("00_Summary/diagnosis_result.json", '{"zip_saved_ok": true}')
                zf.writestr("00_Summary/diagnosis_summary.html", "<html/>")
            self.assertFalse(
                should_cleanup_work_after_pack(
                    zip_path=zpath,
                    zip_saved_ok=True,
                    cancelled=False,
                    copy_failures=["탐색 실패: C:/x (Access denied)"],
                    expected_relpaths={
                        "00_Summary/diagnosis_result.json",
                        "00_Summary/diagnosis_summary.html",
                    },
                )
            )


class TestUiPagesSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_home_primary_cta(self) -> None:
        from app.pages.home import HomePage

        page = HomePage()
        self.assertEqual(page.btn_start.text(), "문제 해결 시작")
        page.set_user_info_status(False)
        self.assertIn("미입력", page.user_info_status.text())

    def test_user_info_flow_modes(self) -> None:
        from app.pages.user_info_page import UserInfoPage

        page = UserInfoPage()
        page.set_flow_mode("troubleshoot")
        self.assertEqual(page.save_btn.text(), "저장하고 다음 단계로")
        self.assertFalse(page.back_btn.isHidden())
        page.set_flow_mode("edit")
        self.assertIn(page.save_btn.text(), ("저장", "기존 정보 수정"))
        self.assertTrue(page.back_btn.isHidden())

    def test_tools_batch_copy_no_admin_history(self) -> None:
        from PyQt6.QtWidgets import QLabel

        from app.pages.tools_page import ToolsPage

        page = ToolsPage()
        texts = [w.text() for w in page.findChildren(QLabel) if w.text()]
        joined = "\n".join(texts)
        self.assertNotIn("기존 관리자 진단", joined)
        self.assertTrue(any("기술지원 도구" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
