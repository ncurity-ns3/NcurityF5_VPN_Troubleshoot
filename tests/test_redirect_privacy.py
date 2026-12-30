"""A redirect address from the VPN server must not be stored anywhere.

The real redirect handling runs; only the HTTP connection is replaced in memory.
All addresses are made up. Output stays in a temp folder.
"""

from __future__ import annotations

import http.client as http
import io
import socket
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import actions, collect_session, dest_test, diagnose, judgment, user_info
from tests.support_paths import isolated_f5_paths
from tests.test_support_pack_masking import COLLECTORS

HOST = "vpn.example.test"
MARK = "zq7hidden"

LOCATIONS = {
    "absolute": f"https://{MARK}.example.test/{MARK}/login?state={MARK}&code={MARK}&token={MARK}#{MARK}",
    "other_port": f"https://{HOST}:8443/{MARK}/",
    "user_in_url": f"https://{MARK}:{MARK}@{HOST}/",
    "http": f"http://{HOST}/{MARK}",
    "root_relative": f"/{MARK}/my.policy?errorcode=19&sid={MARK}",
    "relative": f"{MARK}.php3?x={MARK}",
    "query_only": f"?state={MARK}&code={MARK}",
    "fragment_only": f"#access_token={MARK}",
    "no_scheme": f"//{MARK}.example.test/a",
    "encoded": f"/login?next=https%3A%2F%2F{MARK}.example.test%2F%3Fcode%3D{MARK}",
    "other_scheme": f"myapp://{MARK}/callback?code={MARK}",
    "malformed": f"https://[{MARK}/?token={MARK}",
    "bad_host": f"https://{MARK}\u2100.example.test/?token={MARK}",
}


class RedirectPrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.use = stack.enter_context
        self.use(isolated_f5_paths())
        self.sent: list[tuple[str, str]] = []
        self.answer: tuple[int, str | None] = (200, None)
        self.log: list[str] = []

        def send(conn, method, url, *_args, **_kwargs) -> None:
            self.sent.append((conn.host, url))

        def receive(_conn, *_args, **_kwargs):
            code, location = self.answer
            field = f"Location: {location}\r\n" if location is not None else ""
            wire = f"HTTP/1.1 {code} X\r\n{field}Content-Length: 0\r\nConnection: close\r\n\r\n".encode("utf-8")
            response = http.HTTPResponse(SimpleNamespace(makefile=lambda *_a, **_k: io.BytesIO(wire)))
            response.begin()
            return response

        self.use(patch.object(http.HTTPConnection, "request", new=send))
        self.use(patch.object(http.HTTPConnection, "getresponse", new=receive))
        self.use(patch("urllib.request.getproxies", return_value={}))
        self.use(patch("subprocess.Popen", side_effect=AssertionError("no process in this test")))
        self.use(patch.object(socket, "create_connection", return_value=MagicMock()))
        self.use(patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.0.2.10", 443))]))
        self.use(patch.object(dest_test, "_check_tls_certificate", return_value=(True, "ok")))
        self.use(patch.object(dest_test, "_detect_proxy_summary", return_value="direct"))
        user_info.clear_user_info_cache()
        self.addCleanup(user_info.clear_user_info_cache)
        self.addCleanup(user_info.clear_session_case_confirmed)
        self.addCleanup(collect_session.end_collection_session)
        user_info.save_user_info(
            user_info.UserCaseInfo(user_id="tester", vpn_domain=HOST, issue_time="2026-12-23 10:00", symptom="login")
        )
        user_info.mark_session_case_confirmed()

    def _check(self, code: int, location: str | None) -> diagnose.CheckResult:
        self.answer = (code, location)
        self.sent.clear()
        return diagnose.check_https_vpn(self.log.append)

    def assert_clean(self, text: str) -> None:
        self.assertNotIn(MARK, text.lower())
        self.assertNotIn("location", text.lower())

    def test_only_code_and_redirect_state_are_recorded(self) -> None:
        for name, location in LOCATIONS.items():
            for code in (301, 302, 303, 307, 308):
                with self.subTest(name=name, code=code):
                    result = self._check(code, location)
                    self.assertEqual(self.sent, [(HOST, "/")])
                    self.assertEqual(result.status, "ok")
                    self.assertEqual(result.facts["https_stage"], "redirect")
                    self.assertEqual(result.facts["http_code"], str(code))
                    self.assertEqual(result.tech_detail, f"GET https://{HOST}/ -> HTTP {code} (리다이렉트)")
                    self.assert_clean(repr(result) + repr(self.log))
                    report = diagnose.DiagnosisReport("login_page_fail", "login", [result])
                    self.assertFalse(judgment.judge(report).cause_confirmed)

    def test_redirect_without_an_address_is_the_same_result(self) -> None:
        for location in (None, ""):
            with self.subTest(location=location):
                result = self._check(302, location)
                self.assertEqual((result.status, result.facts["https_stage"]), ("ok", "redirect"))

    def test_address_in_other_responses_is_not_recorded(self) -> None:
        for code in (200, 201, 300, 304, 401, 404, 503):
            with self.subTest(code=code):
                result = self._check(code, LOCATIONS["absolute"])
                self.assertEqual(self.sent, [(HOST, "/")])
                self.assertNotEqual(result.facts["https_stage"], "redirect")
                self.assertEqual(result.facts["http_code"], str(code))
                self.assert_clean(repr(result) + repr(self.log))

    def test_destination_tool_does_not_record_the_address(self) -> None:
        for protocol, port in (("https", 443), ("http", 80)):
            for name, location in LOCATIONS.items():
                with self.subTest(protocol=protocol, name=name):
                    self.answer = (302, location)
                    self.sent.clear()
                    result = dest_test.test_destination(
                        HOST, port, protocol=protocol, log=self.log.append, use_cache=False
                    )
                    self.assertEqual(self.sent, [(HOST, "/")])
                    self.assertEqual(result.http_status, 302)
                    self.assertIn("HTTP 302", result.https_detail or result.http_detail)
                    self.assert_clean(repr(result) + repr(self.log))

    def test_support_zip_and_every_saved_file_are_clean(self) -> None:
        work = collect_session.begin_collection_session()
        work = Path(collect_session.session_work_dir() or work)
        for index, location in enumerate(LOCATIONS.values()):
            self.answer = (302, location)
            report = diagnose.run_diagnosis("login_page_fail", f"case {index}", ["https_vpn"], self.log.append)
            self.assertEqual([item.facts.get("https_stage") for item in report.results], ["redirect"])
            with patch("app.diagnose.time.strftime", return_value=f"20261223_1000{index:02d}"):
                diagnose.save_diagnosis_report(report, self.log.append)
            for protocol, port in (("https", 443), ("http", 8000 + index)):
                result = dest_test.test_destination(HOST, port, protocol=protocol, log=self.log.append, use_cache=False)
                dest_test.write_dest_report(result, self.log.append)

        for name in COLLECTORS:
            self.use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))
        self.use(patch.object(actions, "open_workdir", return_value=actions.ActionResult(True)))
        self.use(patch("app.actions.os.startfile", create=True))
        self.use(patch("app.collect_session.schedule_work_cleanup"))
        from app.paths import diagnosis_results_dir, logs_dir

        actions.collect_support_pack(self.log.append)
        packs = list(diagnosis_results_dir().glob("*.zip"))
        self.assertEqual(len(packs), 1)
        with zipfile.ZipFile(packs[0]) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        reports = [data.decode("utf-8-sig") for name, data in members.items() if "diagnosis_login_page_fail" in name]
        self.assertGreaterEqual(len(reports), len(LOCATIONS))
        for text in reports:
            self.assertIn("HTTP 302 (리다이렉트)", text)
        self.assertTrue([name for name in members if "dest_test_" in name])

        saved = {
            str(path): path.read_bytes()
            for folder in (work, diagnosis_results_dir(), logs_dir())
            for path in folder.rglob("*")
            if path.is_file() and path.suffix != ".zip"
        }
        self.assertTrue(saved)
        for name, data in {**members, **saved}.items():
            with self.subTest(file=name):
                for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
                    self.assertNotIn(MARK.encode(encoding), data.lower())
        self.assert_clean(repr(self.log))


if __name__ == "__main__":
    unittest.main()
