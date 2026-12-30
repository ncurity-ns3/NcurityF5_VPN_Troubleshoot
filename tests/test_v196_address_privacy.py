"""Login values in an address must not reach any saved file, screen log or ZIP."""
from __future__ import annotations

import json
import time
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from app import actions, collect_session, dest_test, diag_context, diag_log, diagnose, net_snapshot, reinstall_debug
from app import user_info
from app.user_info import redact_address, redact_json_value, redact_sensitive_text as mask, redact_user_input
from tests.qt_support import QtTestCase
from tests.support_paths import isolated_f5_paths
from tests.test_support_pack_masking import COLLECTORS

MARK = "Zq7Addr"
TARGET = (
    f"https://{MARK}user:{MARK}pw@portal.example.test:8443/app/list"
    f"?token={MARK}1&session={MARK}2&code={MARK}3&view={MARK}4#{MARK}5"
)
SHOWN = "https://portal.example.test:8443/app/list"


class AddressRuleTests(unittest.TestCase):
    def test_account_query_and_fragment_are_removed(self):
        for text, shown in (
            (TARGET, SHOWN),
            ("HTTPS://a.example.test/x?y=1", "HTTPS://a.example.test/x"),
            ("https://name@a.example.test/", "https://a.example.test/"),
            ("https://name:p/w?1#2@a.example.test/x?y=1", "https://a.example.test/x"),
            ("https://name:p@w@a.example.test/", "https://a.example.test/"),
            ("https://[2001:db8::1]:8443/x?code=1", "https://[2001:db8::1]:8443/x"),
            ("https://a.example.test#frag", "https://a.example.test"),
            ("https://a.example.test/x;jsessionid=ABC?y=1", "https://a.example.test/x"),
            ("f5-vpn://a.example.test/?otc=ABC&server=1", "f5-vpn://a.example.test/"),
            ("주소https://a.example.test/?code=1", "주소https://a.example.test/"),
            ("portal.example.test/x?sid=ABC", "portal.example.test/x"),
            ("GET /my.policy?sid=ABC HTTP/1.1", "GET /my.policy HTTP/1.1"),
            ("응답 수신 (https://a.example.test/x?y=1). 이동", "응답 수신 (https://a.example.test/x). 이동"),
            ("&quot;https://a.example.test/?y=1&quot;, 다음", "&quot;https://a.example.test/&quot;, 다음"),
            (r"https:\/\/n:p@a.example.test\/x?y=1", r"https:\/\/a.example.test\/x"),
        ):
            with self.subTest(text=text):
                self.assertEqual(mask(text), shown)
                self.assertEqual(mask(shown), shown)
                self.assertEqual(redact_user_input(redact_user_input(text)), redact_user_input(text))

    def test_ordinary_addresses_and_results_are_unchanged(self):
        for text in (
            "https://portal.example.test/app/list", "http://10.0.0.20:8080/", "portal.example.test:443",
            "https://[2001:db8::1]/", "https://a.example.test/@team/x", "http=10.0.0.1:8080;https=10.0.0.1:8080",
            "메일: help@example.test", r"C:\Program Files\F5 VPN\f5fpc.exe", "exit code: 1", "error code: 0x80070005",
            "Error code: 619", "DNS가 안 되나요? 확인", "exit=5", "HTTP 302",
        ):
            with self.subTest(text=text):
                self.assertEqual(mask(text), text)

    def test_typed_address_without_scheme(self):
        for text, shown in (
            (f"name:{MARK}@portal.example.test:8443/x?y=1", "portal.example.test:8443/x"),
            (f"{MARK}@portal.example.test", "portal.example.test"),
            ("portal.example.test:8443", "portal.example.test:8443"),
            ("vpn.example.test", "vpn.example.test"), ("[2001:db8::1]:443", "[2001:db8::1]:443"),
            ("2001:db8::1", "2001:db8::1"), ("", ""), (TARGET, SHOWN),
        ):
            with self.subTest(text=text):
                self.assertEqual(redact_address(text), shown)

    def test_login_code_is_still_masked(self):
        for text in (f"code={MARK}", "code=482913", f"error code={MARK}", "auth code: 482913"):
            with self.subTest(text=text):
                self.assertIn("(숨김)", mask(text))

    def test_json_stays_valid(self):
        text = json.dumps({"body": json.dumps({"url": TARGET, "next": "keep"})})
        self.assertEqual(json.loads(json.loads(mask(text))["body"]), {"url": SHOWN, "next": "keep"})
        self.assertEqual(redact_json_value({"url": TARGET}), {"url": SHOWN})

    def test_long_text_is_fast(self):
        for text in ("https://a/?b=" + "(" * 40000, "://" * 20000, "a?b=" * 20000, "https://a:b/" + "@" * 40000):
            started = time.perf_counter()
            mask(text)
            self.assertLess(time.perf_counter() - started, 5.0)


class SavedAddressTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.use = stack.enter_context
        self.paths = self.use(isolated_f5_paths())
        self.use(patch.object(user_info, "_cached", None))
        self.addCleanup(diag_context.clear_diag_context)
        self.addCleanup(collect_session.end_collection_session)
        diag_context.clear_diag_context()

    def assert_clean(self, *extra):
        files = [p for p in self.paths.root.rglob("*") if p.is_file()]
        self.assertTrue(files)
        for path in files:
            if path.suffix == ".zip":
                with zipfile.ZipFile(path) as z:
                    contents = [(n, z.read(n)) for n in z.namelist()]
            else:
                contents = [(path.name, path.read_bytes())]
            for name, data in contents:
                self.assertNotIn(MARK.encode(), data, name)
        for text in extra:
            self.assertNotIn(MARK, text)

    def run_target(self):
        self.assertEqual(diag_context.set_internal_target(TARGET), "")
        result = diagnose.check_internal_target_user()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.tech_detail, SHOWN)
        return diagnose.DiagnosisReport("no_internal", "test", [
            result,
            diagnose.CheckResult("other", "test", "unknown", f"실패 {TARGET}", f"ProxyEnable=1 {TARGET}", evidence=[TARGET]),
        ], recovery_notes=[f"이전 기록 {TARGET}"])

    def test_checks_still_use_the_typed_address(self):
        self.run_target()
        ctx = diag_context.get_diag_context()
        self.assertEqual(ctx.internal_target, TARGET)
        with patch.object(dest_test, "test_destination") as run:
            run.return_value = dest_test.DestTestResult("h", 1, True, "", True, "")
            diagnose.check_https_user_target()
        self.assertEqual(run.call_args.args[:2], ("portal.example.test", 8443))
        self.assertEqual(run.call_args.kwargs["protocol"], "https")

    def test_desktop_report_has_no_login_value(self):
        path = diagnose.save_diagnosis_report(self.run_target())
        text = path.read_text(encoding="utf-8-sig")
        self.assertTrue(path.is_relative_to(self.paths.desktop))
        self.assertIn(f"[ok] internal_target_user: {SHOWN}", text)
        self.assertIn("입력한 점검 대상: portal.example.test:8443", text)
        self.assertIn(f"이전 기록 {SHOWN}", text)
        self.assert_clean()

    def test_pack_and_its_desktop_copy_have_no_login_value(self):
        for name in COLLECTORS:
            self.use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))
        self.use(patch("app.actions.os.startfile", create=True))
        self.use(patch("app.actions.open_workdir"))
        self.use(patch("app.collect_session.schedule_work_cleanup"))
        self.use(patch.object(user_info, "_session_case_confirmed", True))
        user_info.save_user_info(user_info.UserCaseInfo(
            user_id="case_test", issue_time_unknown=True, vpn_domain="vpn.example.test",
            extra_note=f"접속 주소 {TARGET} 에서 발생", error_text=f"error 619 {TARGET}"))
        collect_session.begin_collection_session()
        diagnose.save_diagnosis_report(self.run_target())
        actions.collect_support_pack(lambda _m: None)
        packs = list(self.paths.desktop.rglob("*.zip"))
        self.assertEqual(len(packs), 1)
        with zipfile.ZipFile(packs[0]) as z:
            for name in ("user_info.txt", "diagnosis_result.json", "diagnosis_summary.html"):
                self.assertIn(SHOWN, z.read("00_Summary/" + name).decode("utf-8-sig"))
        self.assertTrue(list(self.paths.desktop.rglob("diagnosis_no_internal_*.txt")))
        self.assert_clean()

    def test_log_files_have_no_login_value(self):
        diag_log.append_diag_event(f"check_error err={TARGET}")
        with patch.object(reinstall_debug, "debug_log_path", return_value=self.paths.logs / "reinstall_debug.log"):
            reinstall_debug.dbg("test", TARGET)
        self.assertEqual(len(list(self.paths.logs.glob("*.log"))), 2)
        self.assert_clean()

    def test_network_result_files_have_no_login_value(self):
        snaps = [net_snapshot.NetworkSnapshot(label=f"VPN 연결 {w}", captured_at="t", pac_url=TARGET, winhttp_proxy=w)
                 for w in ("전", "후")]
        for snap in snaps:
            net_snapshot.save_snapshot(snap)
        self.assertEqual(snaps[0].pac_url, TARGET)
        logs = []
        actions.compare_vpn_snapshots(logs.append)
        dest_test.write_dest_report(dest_test.DestTestResult("h", 443, True, TARGET, False, TARGET, notes=[TARGET]))
        actions.collect_client_info_finalize(self.paths.work / "ClientInfo.txt", [TARGET], 1, [], logs.append)
        names = {p.suffix for p in self.paths.root.rglob("*") if p.is_file()}
        self.assertTrue({".json", ".html", ".txt"} <= names)
        self.assert_clean()

    def test_saved_case_file_keeps_only_the_host(self):
        user_info.save_user_info(user_info.UserCaseInfo(user_id="case", vpn_domain=f"name:{MARK}@vpn.example.test"))
        self.assertIn('"vpn_domain": "vpn.example.test"', user_info._json_path().read_text(encoding="utf-8"))
        self.assert_clean()

    def test_wrong_address_message_has_no_login_value(self):
        for raw in (f"portal.example.test/x?token={MARK}", f"name:{MARK}@portal.example.test/x", TARGET):
            ok, message = dest_test.validate_destination_input(raw, 443)
            self.assertFalse(ok)
            self.assertIn("portal.example.test", message)
            self.assertNotIn(MARK, message)
        for raw in (f"name:{MARK}@portal.example.test", f"{MARK}@portal.example.test", f"portal.example.test?a={MARK}",
                    f"https://name:{MARK}/1@portal.example.test/x"):
            error = diag_context.set_internal_target(raw)
            self.assertTrue(error, raw)
            self.assertNotIn(MARK, error)


class ScreenLogTests(QtTestCase):
    def test_logs_and_detail_rows_have_no_login_value(self):
        from PyQt6.QtWidgets import QLabel

        from app.pages.tools_page import ToolsPage
        from app.pages.user_result import UserProgressPage, UserResultPage, _ExpandableDiagRow

        with isolated_f5_paths() as paths:
            tools = ToolsPage()
            tools.append_log(f"결과 {TARGET}")
            tools._save_console_log()
            saved = [p.read_text(encoding="utf-8-sig") for p in paths.root.rglob("console_log_*.txt")]
            self.assertEqual(len(saved), 1)
            result = UserResultPage()
            result.append_log(TARGET)
            progress = UserProgressPage()
            progress.set_status(f"점검 중 {TARGET}")
            row = _ExpandableDiagRow(diagnose.CheckResult("x", "x", "ok", TARGET, TARGET))
            shown = [tools.log.toPlainText(), result.console.toPlainText(), progress.detail_log.toPlainText(),
                     progress.status.text(), *saved]
            for text in shown:
                self.assertIn(SHOWN, text)
            for text in (*shown, *(label.text() for label in row.findChildren(QLabel))):
                self.assertNotIn(MARK, text)
            for widget in (tools, result, progress, row):
                widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
