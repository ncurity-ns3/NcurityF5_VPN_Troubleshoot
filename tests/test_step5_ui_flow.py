"""STEP 5 / 5-2 — wizard flow, symptom mapping, tools tabs, storage leftovers."""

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
from tests.qt_support import QtTestCase


class TestNavAndSymptoms(unittest.TestCase):
    def test_four_menus(self) -> None:
        labels = [label for label, _ in NAV_ITEMS]
        self.assertEqual(
            labels,
            ["홈", "VPN 문제 해결", "기술지원 도구", "이용 가이드"],
        )

    def test_symptom_ids_and_checks_preserved(self) -> None:
        expected_ids = {
            "install_update_fail",
            "not_running",
            "login_page_fail",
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
        # endpoint_check kept for compatibility but hidden from hub
        self.assertFalse(get_symptom("endpoint_check").user_visible)  # type: ignore[union-attr]
        from app.user_symptoms import get_symptoms_by_group

        visible = {s.id for _, items in get_symptoms_by_group() for s in items}
        self.assertNotIn("endpoint_check", visible)
        self.assertIn("login_page_fail", visible)

    def test_other_error_and_full_scan_separated(self) -> None:
        self.assertIn("기타 오류", get_symptom("other_error").title)  # type: ignore[union-attr]
        self.assertIn("모르겠어요", FULL_SCAN.title)
        self.assertIn("설정을 변경하지 않고", FULL_SCAN.hint)
        # FULL_SCAN is curated, not a blind union of all symptoms
        all_union = {cid for s in SYMPTOMS for cid in s.check_ids}
        self.assertLess(len(FULL_SCAN.check_ids), len(all_union))
        self.assertNotIn("tunnel_policy_hint", FULL_SCAN.check_ids)
        self.assertNotIn("internal_target_config", FULL_SCAN.check_ids)

    def test_user_facing_titles(self) -> None:
        self.assertIn("설치 또는 업데이트", get_symptom("install_update_fail").title)  # type: ignore[union-attr]
        self.assertIn("실행되지", get_symptom("not_running").title)  # type: ignore[union-attr]
        self.assertIn("로그인 화면", get_symptom("login_page_fail").title)  # type: ignore[union-attr]
        self.assertEqual(get_symptom("auth_fail").title, "로그인이 안 돼요")  # type: ignore[union-attr]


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


class TestUiPagesSmoke(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_home_primary_cta(self) -> None:
        from app.pages.home import HomePage

        page = HomePage()
        self.assertEqual(page.btn_start.text(), "문제 해결 시작")

    def test_user_info_blank_and_validation(self) -> None:
        from app.user_info import UserCaseInfo, clear_user_info_cache, save_user_info
        from app.pages.user_info_page import UserInfoPage
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            save_user_info(UserCaseInfo())
            clear_user_info_cache()
            page = UserInfoPage()
            page.prepare_for_new_case()
            self.assertEqual(page.user_id.text(), "")
            self.assertEqual(page.vpn_domain.text(), "")
            self.assertEqual(page.save_btn.text(), "다음")
            page.user_id.setText("")
            page.vpn_domain.setText("")
            page._on_next()
            self.assertFalse(page.err_user_id.isHidden())
            self.assertIn("VPN 로그인 ID", page.err_user_id.text())

    def test_user_info_never_autofills_saved_values(self) -> None:
        from app.user_info import (
            UserCaseInfo,
            clear_session_case_confirmed,
            clear_user_info_cache,
            get_user_info,
            save_user_info,
        )
        from app.pages.user_info_page import UserInfoPage
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            clear_session_case_confirmed()
            save_user_info(
                UserCaseInfo(
                    user_id="real.user",
                    vpn_domain="vpn.company.co.kr",
                    issue_time="2026-01-01 10:00",
                    symptom="이전 증상",
                    error_text="이전 오류",
                    network_env="재택(가정용 인터넷)",
                )
            )
            clear_user_info_cache()
            page = UserInfoPage()
            page.prepare_for_new_case()
            self.assertEqual(page.user_id.text(), "")
            self.assertEqual(page.vpn_domain.text(), "")
            self.assertEqual(page.extra_note.text(), "")
            self.assertEqual(page.error_text.toPlainText(), "")
            self.assertEqual(page.network_env.currentIndex(), -1)
            # Disk copy remains; only UI auto-fill is blocked
            self.assertEqual(get_user_info().user_id, "real.user")

    def test_within_session_back_next_keeps_inputs(self) -> None:
        from app.pages.vpn_wizard import VpnWizardPage
        from app.user_info import clear_session_case_confirmed, clear_user_info_cache
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            clear_session_case_confirmed()
            wiz = VpnWizardPage()
            wiz.begin_new_session()
            wiz.info_page.user_id.setText("keep.user")
            wiz.info_page.vpn_domain.setText("vpn.keep.co.kr")
            wiz.info_page.extra_note.setText("memo")
            wiz.go_symptoms()
            self.assertEqual(wiz.current_step, wiz.STEP_SYMPTOM)
            wiz.show_step(wiz.STEP_INFO)
            self.assertEqual(wiz.info_page.user_id.text(), "keep.user")
            self.assertEqual(wiz.info_page.vpn_domain.text(), "vpn.keep.co.kr")
            self.assertEqual(wiz.info_page.extra_note.text(), "memo")

    def test_resolve_skips_stale_vpn_until_session_confirmed(self) -> None:
        from app.resolve import resolve_vpn_fqdn
        from app.user_info import (
            UserCaseInfo,
            clear_session_case_confirmed,
            clear_user_info_cache,
            mark_session_case_confirmed,
            save_user_info,
        )
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            clear_session_case_confirmed()
            save_user_info(
                UserCaseInfo(user_id="old", vpn_domain="old.vpn.example.com", issue_time="발생 시각 모름", issue_time_unknown=True)
            )
            clear_user_info_cache()
            host, src = resolve_vpn_fqdn()
            self.assertNotEqual(src, "user_info")
            mark_session_case_confirmed()
            host2, src2 = resolve_vpn_fqdn()
            self.assertEqual(src2, "user_info")
            self.assertIn("old.vpn.example.com", host2)

    def test_symptom_select_then_start(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        self.assertFalse(page.start_btn.isEnabled())
        page._on_select("auth_fail")
        self.assertEqual(page.selected_symptom_id(), "auth_fail")
        self.assertTrue(page.start_btn.isEnabled())
        self.assertIn(FULL_SCAN.id, page._cards)

    def test_tools_tabs(self) -> None:
        from app.pages.tools_page import ToolsPage
        from app.workflows import TOOL_SECTIONS

        page = ToolsPage()
        self.assertEqual(page.tabs.count(), len(TOOL_SECTIONS))
        titles = [page.tabs.tabText(i) for i in range(page.tabs.count())]
        self.assertEqual(titles, [s.title for s in TOOL_SECTIONS])

    def test_wizard_steps(self) -> None:
        from app.pages.vpn_wizard import VpnWizardPage

        wiz = VpnWizardPage()
        wiz.begin_new_session()
        self.assertEqual(wiz.current_step, wiz.STEP_INFO)
        wiz.go_symptoms()
        self.assertEqual(wiz.current_step, wiz.STEP_SYMPTOM)

    def test_home_resume_cta_when_session_active(self) -> None:
        from app.pages.home import HomePage

        page = HomePage()
        page.set_solve_session_state(True, "사용자 정보 입력 완료 · 증상 선택 단계")
        self.assertTrue(page.btn_start.isHidden())
        self.assertFalse(page.resume_row.isHidden())
        self.assertEqual(page.btn_continue.text(), "이어서 진행하기")
        self.assertEqual(page.btn_restart.text(), "새로 시작")
        self.assertIn("증상 선택", page.session_status.text())
        page.set_solve_session_state(False)
        self.assertFalse(page.btn_start.isHidden())
        self.assertTrue(page.resume_row.isHidden())

    def test_menu_reentry_keeps_wizard_session(self) -> None:
        from app.main_window import MainWindow
        from app.user_info import clear_session_case_confirmed, clear_user_info_cache
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            clear_session_case_confirmed()
            with patch.object(MainWindow, "_start_health_check", lambda self: None):
                win = MainWindow()
            self.assertFalse(win.wizard.has_active_session())
            win._enter_vpn_solve()
            self.assertTrue(win.wizard.has_active_session())
            win.wizard.info_page.user_id.setText("keep.user")
            win.wizard.info_page.vpn_domain.setText("vpn.keep.co.kr")
            win.wizard.go_symptoms()
            win.wizard.symptom_page._on_select("auth_fail")
            self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)

            win._goto("home")
            self.assertTrue(win.home.btn_start.isHidden())
            self.assertFalse(win.home.resume_row.isHidden())

            win._goto("tools")
            win._enter_vpn_solve(from_nav=True)
            self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)
            self.assertEqual(win.wizard.info_page.user_id.text(), "keep.user")
            self.assertEqual(win.wizard.symptom_page.selected_symptom_id(), "auth_fail")

            win._enter_vpn_solve(force_new=True)
            self.assertEqual(win.wizard.current_step, win.wizard.STEP_INFO)
            self.assertEqual(win.wizard.info_page.user_id.text(), "")
            self.assertEqual(win.wizard.symptom_page.selected_symptom_id(), "")

    def test_issue_hub_selection_label_in_footer(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        self.assertEqual(page.selection_lbl.text(), "증상을 선택해 주세요.")
        page._on_select("slow")
        self.assertIn("느려요", page.selection_lbl.text())


if __name__ == "__main__":
    unittest.main()
