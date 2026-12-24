"""Support pack regressions. Only synthetic cases, isolated folders and mocked collectors."""
from __future__ import annotations

import json
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from app import actions, collect_session, diagnose, f5_log_parse, judgment, user_info
from tests.qt_support import QtTestCase
from tests.support_paths import isolated_f5_paths
from tests.test_support_pack_masking import COLLECTORS


class CaseNoteAndPackTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.paths = use(isolated_f5_paths())
        use(patch.object(user_info, "_cached", None))
        use(patch.object(user_info, "_session_case_confirmed", False))
        use(patch("app.actions.os.startfile", create=True))
        use(patch("app.actions.open_workdir"))
        use(patch("app.collect_session.schedule_work_cleanup"))
        collect_session.begin_collection_session()
        stack.callback(collect_session.end_collection_session)
        self.work = Path(collect_session.session_work_dir())
        self.collectors = {}
        for name in COLLECTORS:
            if name != "analyze_f5_logs":
                self.collectors[name] = use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))

    def save(self, note):
        case = user_info.UserCaseInfo(user_id="case_test", issue_time_unknown=True,
                                      vpn_domain="vpn.example.test", extra_note=note)
        paths = user_info.save_user_info(case)
        user_info.mark_session_case_confirmed()
        return paths

    def pack(self, **flags):
        result = actions.collect_support_pack(lambda _: None, **flags)
        with zipfile.ZipFile(result.message) as z:
            self.assertIsNone(z.testzip())
            data = {name: z.read(name) for name in z.namelist()}
        summary = json.loads(data["00_Summary/diagnosis_result.json"])
        self.assertTrue(summary["zip_saved_ok"])
        return result, summary, data

    def test_note_is_masked_before_selection_and_survives_recheck(self):
        note = ("문의재현 <test> 비밀번호는 Example543! session_id=ExampleABC OTP=847219 "
                "https://vpn.example.test/?state=TestState123&sid=TestSID456#Frag999")
        paths = self.save(note)
        for path in paths:
            local = path.read_text(encoding="utf-8-sig")
            self.assertIn("문의재현", local)
            for secret in ("Example543", "ExampleABC", "847219", "TestState123", "TestSID456", "Frag999"):
                self.assertNotIn(secret, local)
        for title in ("이전 증상", "새 증상", "새 증상"):
            user_info.clear_user_info_cache()
            user_info.set_selected_symptom_title(title)
        result, summary, data = self.pack()
        self.assertTrue(result.ok)
        self.assertEqual(summary["symptom"], "새 증상")
        self.assertIn("문의재현", summary["extra_note"])
        for name in ("user_info.txt", "diagnosis_result.json", "diagnosis_summary.html"):
            text = data["00_Summary/" + name].decode("utf-8-sig")
            self.assertIn("문의재현", text)
            self.assertIn("새 증상", text)
            self.assertNotIn("이전 증상", text)
        html = data["00_Summary/diagnosis_summary.html"].decode()
        self.assertIn("&lt;test&gt;", html)
        self.assertNotIn("<test>", html)
        for raw in data.values():
            for secret in (b"Example543", b"ExampleABC", b"847219", b"TestState123", b"TestSID456", b"Frag999"):
                self.assertNotIn(secret, raw)

    def test_legacy_record_has_no_note(self):
        p, _ = user_info.save_user_info(user_info.UserCaseInfo())
        p.write_text(json.dumps({"symptom": "old title"}), encoding="utf-8")
        user_info.clear_user_info_cache()
        self.assertEqual(user_info.get_user_info().extra_note, "")

    def test_unconfirmed_case_excludes_note(self):
        self.save("PREVIOUS_CASE_NOTE")
        user_info.clear_session_case_confirmed()
        _, summary, members = self.pack()
        self.assertEqual(summary["extra_note"], "")
        self.assertFalse(any(b"PREVIOUS_CASE_NOTE" in content for content in members.values()))

    def test_note_does_not_classify_authentication(self):
        self.save("OTP 인증 실패 https://[invalid/ untrusted")
        self.assertEqual(diagnose.check_error_message_hint().status, "skip")

    def test_default_pack_skips_optional_analysis_without_sources(self):
        result, summary, members = self.pack()
        self.assertEqual(result.status_code, "ok")
        self.assertTrue(summary["collection_ok"])
        self.assertFalse(summary["failed_or_partial"])
        self.assertIn("analyze_f5_logs", " ".join(summary["unexamined"]))
        self.assertNotIn("03_F5/f5_log_analysis.txt", members)
        for action in ("collect_f5_logs", "collect_event_logs"):
            self.collectors[action].assert_not_called()

    def test_selected_report_failure_stays_partial(self):
        self.collectors["collect_f5_logs"].return_value = actions.ActionResult(False, "", status_code="failed")
        result, summary, _ = self.pack(include_f5_report=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, "partial")
        self.assertIn("collect_f5_logs:failed", summary["failed_or_partial"])

    def test_required_collection_failure_stays_partial(self):
        self.collectors["collect_client_info"].return_value = actions.ActionResult(False, "", status_code="failed")
        result, summary, _ = self.pack()
        self.assertEqual(result.status_code, "partial")
        self.assertIn("collect_client_info:failed", summary["failed_or_partial"])

    def test_available_sources_are_still_analyzed(self):
        (self.work / "TunnelServer.log").write_text("ordinary test line", encoding="utf-8")
        result, summary, data = self.pack()
        self.assertTrue(result.ok)
        self.assertIn("03_F5/f5_log_analysis.txt", data)
        self.assertNotIn("analyze_f5_logs", " ".join(summary["unexamined"]))

    def test_real_analysis_read_error_stays_partial(self):
        (self.work / "TunnelServer.log").write_text("ordinary test line", encoding="utf-8")
        error = f5_log_parse.LogAnalysisReport(failed_files=[("TunnelServer.log", "read error")])
        with patch.object(f5_log_parse, "analyze_logs_detailed", return_value=error):
            result, summary, _ = self.pack()
        self.assertFalse(result.ok)
        self.assertIn("analyze_f5_logs:failed", summary["failed_or_partial"])


class DiagnosisEvidenceTests(unittest.TestCase):
    def test_redacted_field_is_not_a_cause(self):
        for field in ("password=Demo1!", "OTP=123456", "비밀번호는 Demo123!", '"password":"Demo456!"'):
            with self.subTest(field=field):
                info = user_info.UserCaseInfo(error_text="error 619 " + field)
                with patch.object(user_info, "get_user_info", return_value=info):
                    check = diagnose.check_error_message_hint()
                self.assertNotIn("auth_cause", check.facts)
                self.assertNotEqual(check.status, "needs_admin")

    def test_explicit_auth_failures_are_not_lost(self):
        for message, kind in (("비밀번호가 올바르지 않습니다", "credential"),
                              ("OTP 인증에 실패했습니다 password=(숨김)", "otp"),
                              ("invalid password token=(숨김)", "credential"),
                              ("account locked", "account")):
            self.assertEqual(diagnose._auth_category(message), kind)

    def test_check_names_cover_registered_checks(self):
        self.assertFalse(set(diagnose.CHECKS) - set(diagnose.CHECK_PROGRESS_LABELS))

    def test_post_disconnect_advice_keeps_vpn_off(self):
        report = diagnose.DiagnosisReport("post_disconnect_net", "test", [
            diagnose.CheckResult("https_public", "test", "ok", "test")
        ])
        text = judgment.judge(report).user_summary
        self.assertIn("종료한 상태", text)
        self.assertNotIn("VPN을 다시 사용", text)

    def test_masked_field_names_are_not_a_cause(self):
        for message in (
            "error 619 password=(숨김)",
            "error 619 OTP=(숨김) token=(숨김)",
            "오류 619 일회용 비밀번호=(숨김)",
            "error 619 SAMLResponse=(숨김)",
            "error 619 https://vpn.example.test/?saml_sso=(숨김)",
            'error 619 {"password":"(숨김)","otp":"(숨김)"}',
            "error 619 <password>(숨김)</password>",
            "password=(숨김) 연결 실패",
            "OTP=(숨김) 만료된 인증서 오류",
            "오류 619 아이디: case_test",
        ):
            with self.subTest(message=message):
                self.assertEqual(diagnose._auth_category(message), "")

    def test_failure_that_names_a_masked_field_is_kept(self):
        for message, kind in (
            ("OTP 123456 인증 실패", "otp"),
            ("OTP=847219 인증에 실패했습니다", "otp"),
            ("OTP 123456 인증 실패 error 619 password=Demo123! token=DemoABC", "otp"),
            ("일회용 비밀번호 123456 이 올바르지 않습니다", "otp"),
            ("invalid password Demo123!", "credential"),
            ("password=Demo123! is incorrect", "credential"),
            ("password is incorrect!", "credential"),
            ("비밀번호는 Demo123! 로그인 실패", "credential"),
            ("SAML authentication failed SAMLResponse=PHNhbWw", "saml"),
        ):
            with self.subTest(message=message):
                masked = user_info.redact_sensitive_text(message)
                self.assertNotIn("Demo123", masked)
                self.assertEqual(diagnose._auth_category(masked), kind)

    def test_login_failure_with_several_fields_does_not_guess(self):
        self.assertEqual(diagnose._auth_category("로그인 실패 OTP=(숨김) password=(숨김)"), "")

    def test_failure_on_another_line_is_not_joined_to_a_field(self):
        self.assertEqual(diagnose._auth_category("로그인 실패\nerror 619 password=(숨김)"), "")

    def test_no_problem_summary_follows_the_symptom(self):
        off = diagnose.DiagnosisReport("post_disconnect_net", "test", []).summary()
        self.assertIn("종료한 상태", off)
        self.assertNotIn("VPN을 다시 사용", off)
        self.assertIn("다시 시도", diagnose.DiagnosisReport("slow", "test", []).summary())


class NoteMaskingTests(unittest.TestCase):
    def test_common_ways_to_write_a_secret(self):
        for note in ("비번 Demo1234", "비번은1234", "pw: Demo1234", "ID/PW: case/1234", "암호 Demo1234",
                     "인증코드 481234", "인증 코드: 481234", "password is Demo1234", "비밀번호1234"):
            with self.subTest(note=note):
                masked = user_info.redact_user_input("재현됨 " + note)
                self.assertTrue(masked.startswith("재현됨 "))
                self.assertIn("(숨김)", masked)
                self.assertNotIn("1234", masked)
                self.assertEqual(user_info.redact_user_input(masked), masked)

    def test_ordinary_notes_are_unchanged(self):
        for note in ("암호화 방식 AES256 사용", "비밀번호 변경 후 발생", "OTP 앱을 바꿨어요", "OTP failed(619)",
                     "password is incorrect!", "회의실에서만 끊겨요"):
            with self.subTest(note=note):
                self.assertEqual(user_info.redact_user_input(note), note)

    def test_masked_url_stays_readable(self):
        self.assertEqual(
            user_info.redact_user_input("https://vpn.example.test/?state=Demo1&lang=ko#Demo2"),
            "https://vpn.example.test/",
        )


class LogDiscoveryTests(unittest.TestCase):
    def check(self, notes):
        with patch("app.collect_fs.iter_files_safe", return_value=([], notes)):
            return f5_log_parse.can_skip_optional_analysis(Path(__file__).parent)

    def test_read_problem_after_many_exclusions_is_not_lost(self):
        many = [f"파일 유형 제외: {n}.png" for n in range(200)]
        self.assertTrue(self.check(many))
        self.assertFalse(self.check([*many, "탐색 실패: C:/x (denied)"]))
        self.assertFalse(self.check([*many, "항목 확인 실패: x.log (denied)"]))

    def test_file_name_is_not_a_read_problem(self):
        self.assertTrue(self.check(["파일 유형 제외: 접속 실패.png"]))


class FaultLogTests(unittest.TestCase):
    def test_fault_log_reads_only_the_failing_thread(self):
        from app import diag_log

        with isolated_f5_paths(), patch.object(diag_log, "_FAULT_ENABLED", False), \
                patch.object(diag_log, "_FAULT_FILE", None), \
                patch.object(diag_log.faulthandler, "enable") as enable:
            diag_log.enable_fault_handler()
            diag_log._FAULT_FILE.close()
        self.assertIs(enable.call_args.kwargs["all_threads"], False)


class CaseNoteWindowTests(QtTestCase):
    """The real window from the first form to the next case. Diagnosis itself is replaced."""

    def setUp(self):
        from PyQt6.QtWidgets import QMessageBox

        from app import main_window

        self.mw = main_window
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        use(isolated_f5_paths())
        use(patch.object(user_info, "_cached", None))
        use(patch.object(user_info, "_session_case_confirmed", False))
        use(patch.object(main_window.MainWindow, "_start_health_check", lambda self: None))
        use(patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes))
        use(patch.object(QMessageBox, "information"))
        self.runs = []
        runs = self.runs

        def run(worker, symptom_id):
            runs.append((symptom_id, user_info.get_user_info().extra_note, user_info.get_user_info().symptom))
            worker.finished.emit(diagnose.DiagnosisReport(symptom_id, symptom_id, [
                diagnose.CheckResult("https_public", "test", "ok", "test")
            ]))

        use(patch.object(main_window._DiagnoseWorker, "run", run))
        self.win = main_window.MainWindow()
        self.win._startup_hold_worker_thread.join(10)
        if self.win._startup_hold_pending:
            self.win._poll_startup_hold()
        self.win.show()

    def wait(self, condition):
        import time

        from tests.qt_support import application

        deadline = time.perf_counter() + 10
        while not condition() and time.perf_counter() < deadline:
            application().processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def diagnose(self, start):
        count = len(self.runs)
        start()
        self.wait(lambda: len(self.runs) > count and self.win._diag_thread is None)

    def fill(self, note):
        page = self.win.user_info
        page.user_id.setText("case_test")
        page.vpn_domain.setText("vpn.example.test")
        page.extra_note.setText(note)
        page.save_btn.click()

    def test_note_is_kept_in_one_case_and_cleared_for_the_next(self):
        win = self.win
        win.home.start_troubleshoot.emit()
        self.fill("회의실에서만 발생 비밀번호는 Demo1234!")
        kept = "회의실에서만 발생 비밀번호는 (숨김)"
        self.assertEqual(user_info.get_user_info().extra_note, kept)

        self.diagnose(lambda: win.issues.run_symptom.emit("slow"))
        self.diagnose(win.user_result.recheck.emit)
        win.nav_list.setCurrentRow(0)
        win.home.continue_troubleshoot.emit()
        self.diagnose(win.user_result.recheck.emit)
        win.user_result.choose_other.emit()
        self.diagnose(lambda: win.issues.run_symptom.emit("post_disconnect_net"))
        self.assertEqual([r[0] for r in self.runs], ["slow", "slow", "slow", "post_disconnect_net"])
        self.assertEqual({r[1] for r in self.runs}, {kept})
        self.assertEqual(len({r[2] for r in self.runs}), 2)

        win.home.restart_troubleshoot.emit()
        self.assertEqual(win.user_info.extra_note.text(), "")
        self.assertFalse(user_info.is_session_case_confirmed())
        self.fill("")
        self.assertEqual(user_info.get_user_info().extra_note, "")
        self.assertEqual(user_info.get_user_info().symptom, "")

    def test_home_findings_are_recorded_as_the_symptom(self):
        from app.health import HealthItem

        win = self.win
        win.user_info.prepare_for_new_case()
        win.user_info.user_id.setText("case_test")
        win.user_info.vpn_domain.setText("vpn.example.test")
        win.user_info.extra_note.setText("회의실에서만 발생")
        win.wizard._session_active = False
        win.home.set_health("Unhealthy", "", [], [HealthItem("F5 서비스 동작", "fail", "서비스 중지")])
        self.diagnose(win.home.btn_solve_found.click)
        self.assertEqual(self.runs, [("home_findings", "회의실에서만 발생", "홈 화면에서 발견된 항목 점검")])

    def test_save_dialog_names_the_private_data_in_the_default_pack(self):
        from PyQt6.QtWidgets import QCheckBox, QDialog, QLabel

        seen = {}

        def reject(dialog):
            seen["text"] = "\n".join(label.text() for label in dialog.findChildren(QLabel))
            seen["checked"] = [box.isChecked() for box in dialog.findChildren(QCheckBox)]
            return QDialog.DialogCode.Rejected

        self.win._last_report = diagnose.DiagnosisReport("slow", "test", [])
        with patch.object(QDialog, "exec", reject):
            self.win._save_last_report()
        default_part = seen["text"].split("아래 원본 자료")[0]
        for word in ("로그인 ID", "VPN 주소", "사용자 이름", "PC 이름", "IP 주소"):
            self.assertIn(word, default_part)
        self.assertEqual(seen["checked"], [False, False])
