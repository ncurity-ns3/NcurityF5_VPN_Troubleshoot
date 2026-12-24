"""Builds a real support ZIP and checks the final members for secret values.

All secrets are made up. Collectors are mocked and files stay in a temp folder.
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from app import actions, collect_session, user_info
from app.user_info import UserCaseInfo, redact_json_value, redact_sensitive_text, redact_user_input

COLLECTORS = (
    "collect_client_info", "collect_event_logs", "collect_reliability", "collect_f5_components",
    "collect_endpoint_detail", "collect_browser_vpn_detail", "collect_security_status",
    "analyze_msi_failures", "collect_filtered_events", "collect_f5_logs", "analyze_f5_logs",
)

# Every fake secret contains this marker, so one search finds any of them.
MARK = "Zq7Fake"

USER_FIELDS = {
    "user_id": f"tester password={MARK}Pw1&tail{MARK}",
    "issue_time": f"2026-12-23 10:00 otp={MARK}Otp1",
    "vpn_domain": f"https://name:{MARK}Pw2@vpn.example.test/?access_token={MARK}Tok1#{MARK}Frag",
    "network_env": f"Wi-Fi session_id={MARK}Ses1;{MARK}Ses2",
    "symptom": f"<script>alert('x')</script> MRHSession={MARK}Ses3 & <b>연결 실패</b>",
    "error_text": (
        f'{{"password":"{MARK}Pw3","otp":987654321}} Authorization: Bearer {MARK}Tok2 '
        f"비밀번호: {MARK}Pw4!&x{MARK} 고유오류 ABC"
    ),
}

LOG_TEXT = (
    f"2026-12-23 10:00:00 Cookie: LastMRH_Session={MARK}Ses4; other={MARK}Ses5\n"
    f"password={MARK}Pw5\nAuthorization: Basic {MARK}Tok3\nOTP: {MARK}Otp2\n"
    f"<password>{MARK}Pw6</password> <item token=\"{MARK}Tok4\"/>\n정상 기록 KEEP_THIS_LINE\n"
)


class MaskingRuleTests(unittest.TestCase):
    def test_secret_forms_are_masked(self) -> None:
        forms = [
            f"password={MARK}", f'password="{MARK} {MARK}"', f"pwd: '{MARK}'", f"OTP {MARK}123",
            f"비밀번호는 {MARK}1!", f"session-id={MARK}", f"auth_token: {MARK}", f"Bearer {MARK}abc",
            f'{{"session_id": "{MARK}"}}', f'{{\\"password\\": \\"{MARK}\\"}}',
            f"&quot;token&quot;: &quot;{MARK}&quot;", f"<otp>{MARK}</otp>", f"SAMLResponse={MARK}",
        ]
        for text in forms:
            with self.subTest(text=text):
                self.assertNotIn(MARK, redact_sensitive_text(text))
        self.assertNotIn("654321", redact_sensitive_text('{"otp": 654321}'))

    def test_diagnostic_text_is_kept(self) -> None:
        for text in (
            "password expired", "비밀번호 오류 2회", "SessionTimeout=300",
            "OTP verification succeeded, error=0", "알 수 없는 고유 오류 XYZ", "vpn.example.test:8443",
        ):
            with self.subTest(text=text):
                self.assertEqual(redact_sensitive_text(text), text)
                self.assertEqual(redact_user_input(text), text)

    def test_masking_twice_does_not_damage_markup(self) -> None:
        for text in ("<li>비밀번호=(숨김)</li>", "<li>Cookie: (숨김)</li>", "<li>password=(숨김)</li>"):
            self.assertEqual(redact_sensitive_text(text), text)

    def test_long_repetitive_text_is_masked_quickly(self) -> None:
        for filler in ("a-" * 20000, "\\" * 40000):
            with self.subTest(filler=filler[:4]):
                started = time.perf_counter()
                masked = redact_sensitive_text(filler + "\npassword=Zx9-Secret")
                elapsed = time.perf_counter() - started
                self.assertNotIn("Zx9-Secret", masked)
                self.assertLess(elapsed, 5.0)

    def test_nested_escaped_json_is_masked(self) -> None:
        text = json.dumps({"password": "Zx9-Secret"})
        for depth in range(1, 4):
            text = json.dumps({"body": text})
            with self.subTest(depth=depth):
                self.assertNotIn("Zx9-Secret", redact_sensitive_text(text))

    def test_json_is_masked_by_value(self) -> None:
        masked = redact_json_value({"otp": 123456, "note": f"password={MARK}", "items": [1, True, None]})
        self.assertEqual(masked, {"otp": "(숨김)", "note": "password=(숨김)", "items": [1, True, None]})


class SupportPackZipTests(unittest.TestCase):
    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.use = stack.enter_context
        self.root = Path(self.use(tempfile.TemporaryDirectory()))
        self.info = UserCaseInfo(**USER_FIELDS)
        self.addCleanup(collect_session.end_collection_session)
        self.addCleanup(user_info.clear_session_case_confirmed)
        collect_session.begin_collection_session(work_dir=self.root)
        user_info.mark_session_case_confirmed()
        for target, value in (
            ("app.actions.troubleshoot_dir", self.root),
            ("app.paths.diagnosis_results_dir", self.root / "out"),
            ("app.user_info.get_user_info", self.info),
            ("app.actions.open_workdir", actions.ActionResult(True)),
            ("app.actions.os.startfile", None),
        ):
            self.use(patch(target, return_value=value))
        (self.root / "out").mkdir()
        for name in COLLECTORS:
            self.use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))
        system = self.root / "01_System"
        system.mkdir()
        (system / "client.log").write_text(LOG_TEXT, encoding="utf-8")
        (system / "utf16.log").write_text(LOG_TEXT, encoding="utf-16")
        (system / "utf16_no_bom.log").write_bytes(LOG_TEXT.encode("utf-16-le"))
        (system / "korean.txt").write_bytes(LOG_TEXT.encode("cp949"))
        (system / "extra.json").write_text(
            json.dumps({"session": f"{MARK}Ses6", "text": f"비밀번호: {MARK}Pw7", "count": 3}, ensure_ascii=False),
            encoding="utf-8",
        )

    def _pack(self) -> dict[str, bytes]:
        actions.collect_support_pack(lambda _message: None)
        packs = list((self.root / "out").glob("*.zip"))
        self.assertEqual(len(packs), 1)
        with zipfile.ZipFile(packs[0]) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), len(set(names)))
            return {name: archive.read(name) for name in names}

    def test_no_secret_remains_in_any_final_member(self) -> None:
        members = self._pack()
        suffixes = {Path(name).suffix for name in members}
        self.assertTrue({".json", ".html", ".txt", ".log"} <= suffixes)
        for name, data in members.items():
            with self.subTest(member=name):
                for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
                    self.assertNotIn(MARK.encode(encoding), data)
                self.assertNotIn(b"987654321", data)
        for name in ("client.log", "utf16.log", "utf16_no_bom.log", "korean.txt"):
            self.assertIn("정상 기록 KEEP_THIS_LINE", members[f"01_System/{name}"].decode("utf-8"))

    def test_final_json_is_valid_masked_and_marked_saved(self) -> None:
        members = self._pack()
        result = json.loads(members["00_Summary/diagnosis_result.json"].decode("utf-8"))
        self.assertIs(result["zip_saved_ok"], True)
        for field in USER_FIELDS:
            with self.subTest(field=field):
                if field == "vpn_domain":
                    self.assertEqual(result[field], "https://vpn.example.test/")
                    continue
                self.assertIn("(숨김)", result[field])
        self.assertIn("고유오류 ABC", result["error_text"])
        self.assertIn("vpn.example.test", result["vpn_domain"])
        extra = json.loads(members["01_System/extra.json"].decode("utf-8"))
        self.assertEqual(extra, {"session": "(숨김)", "text": "비밀번호=(숨김)", "count": 3})
        disk = (self.root / "00_Summary" / "diagnosis_result.json").read_bytes()
        self.assertEqual(json.loads(disk), result)

    def test_failed_finalize_also_leaves_masked_json_on_disk(self) -> None:
        with patch("app.collect_session.rewrite_zip_member", return_value=False):
            result = actions.collect_support_pack(lambda _message: None)
        self.assertFalse(result.ok)
        disk = (self.root / "00_Summary" / "diagnosis_result.json").read_text(encoding="utf-8")
        self.assertIs(json.loads(disk)["zip_saved_ok"], False)
        self.assertNotIn(MARK, disk)

    def test_html_summary_escapes_user_input(self) -> None:
        html = self._pack()["00_Summary/diagnosis_summary.html"].decode("utf-8")
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;b&gt;연결 실패&lt;/b&gt;", html)
        self.assertEqual(html.count("<li>"), html.count("</li>"))
        self.assertTrue(html.rstrip().endswith("</html>"))


if __name__ == "__main__":
    unittest.main()
