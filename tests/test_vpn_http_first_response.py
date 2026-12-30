"""VPN 웹 검사 첫 응답 회귀 테스트. 프로젝트 루트에서 별도 프로세스로 실행.
python -m unittest discover -s tests -p test_vpn_http_first_response.py -v

tests/에 복사. 기존 검사와 별개로 urlopen과 리다이렉트 처리기는 실제로 실행하고,
HTTPConnection의 요청/응답만 메모리로 대체. 외부 통신과 OS 명령 실행은 차단.
95d45e3에서는 리다이렉트 추적 및 503 판정에 실패하는 것이 예상 결과임.
"""
import http.client as http
import io
import socket
import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

if sys.platform != "win32" and "winreg" not in sys.modules:
    sys.modules["winreg"] = MagicMock()

from app import diagnose, judgment, user_info

HOST = "vpn.example.test"
MARK = "TEST_SECRET_9821"


class FirstResponse(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.sent = []
        self.first = (200, None)
        self.blocked = []
        def deny(*args, **kwargs):
            self.blocked.append(True)
            raise AssertionError("실제 통신 및 시스템 명령 금지")
        for key in ("socket.create_connection", "socket.getaddrinfo", "socket.gethostbyname",
                    "socket.socket.connect", "socket.socket.connect_ex", "subprocess.Popen", "os.system"):
            use(patch(key, new=deny))
        use(patch("urllib.request.getproxies", return_value={}))
        use(patch("urllib.request._opener", None))
        use(patch.object(user_info, "_session_case_confirmed", True))
        use(patch.object(user_info, "_cached", user_info.UserCaseInfo(vpn_domain=HOST)))

        def send(conn, method, url, *args, **kwargs):
            self.sent.append((isinstance(conn, http.HTTPSConnection), conn.host, conn.port, method, url))

        def receive(conn, *args, **kwargs):
            code, location = self.first if len(self.sent) == 1 else (200, None)
            fields = f"Location: {location}\r\n" if location else ""
            wire = (f"HTTP/1.1 {code} {http.responses[code]}\r\n{fields}"
                    "Content-Length: 0\r\nConnection: close\r\n\r\n").encode("ascii")
            resp = http.HTTPResponse(SimpleNamespace(makefile=lambda *a, **k: io.BytesIO(wire)))
            resp.begin()
            return resp
        use(patch.object(http.HTTPConnection, "request", new=send))
        use(patch.object(http.HTTPConnection, "getresponse", new=receive))

    def probe(self, code, location=None):
        self.first = (code, location)
        self.sent.clear()
        log = []
        result = diagnose.check_https_vpn(log.append)
        self.assertFalse(self.blocked)
        self.assertEqual([(True, HOST, 443, "GET", "/")], self.sent, "최초 요청만 허용")
        self.assertEqual(str(code), str(result.facts.get("http_code")), "최초 응답 코드 보존")
        self.assertNotIn(MARK, repr((result, log)))
        report = diagnose.DiagnosisReport("login_page_fail", "login", [result])
        case = judgment.judge(report)
        self.assertFalse([a for a in case.advice if a.action_id != "collect_logs"])
        if 300 <= code < 400:
            self.assertEqual("redirect", result.facts.get("https_stage"))
            self.assertIn(result.status, ("ok", "info"))
            self.assertFalse(case.cause_confirmed)
        return result, report

    def test_direct_200(self):
        result, _ = self.probe(200)
        self.assertEqual("ok", result.status)
        self.assertNotEqual("redirect", result.facts.get("https_stage"))

    def test_relative_apm_location(self):
        self.probe(302, "/my.logout.php3?errorcode=19")

    def test_other_host(self):
        self.probe(302, "https://login.example.test/sso?token=" + MARK)

    def test_no_downgrade_request(self):
        self.probe(302, "http://vpn.example.test/login")

    def test_other_redirects(self):
        for code in (301, 303, 307, 308):
            with self.subTest(code=code):
                self.probe(code, "/login")

    def test_service_unavailable(self):
        result, report = self.probe(503)
        self.assertNotEqual("ok", result.status)
        self.assertNotEqual("N", judgment.screen_kind(report))


if __name__ == "__main__":
    unittest.main()
