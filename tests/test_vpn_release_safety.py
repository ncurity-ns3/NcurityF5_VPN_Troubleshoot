"""95d45e3 기준 진단·수집·복구 회귀 검사. 제품 저장소 루트에서 별도 프로세스로 실행.

python -m unittest discover -s tests -p test_vpn_release_safety.py -v
이 파일을 tests/에 둔 경우의 명령. 관리자 권한, 실제 서버, 설치 파일이 필요하지 않음.
테스트는 올바른 동작을 기대하므로 기존 버전에서는 알려진 문제에서 실패해야 함.
"""
from __future__ import annotations

import ctypes
import os
import socket
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

if sys.platform != "win32" and "winreg" not in sys.modules:
    # Linux 독립 실행 시 import만 지원. 실제 Windows API 검증에 사용하지 말 것.
    sys.modules["winreg"] = MagicMock()

from app import actions, collect_session, dest_test, diag_context, diagnose
from app import edge_install, f5_log_parse, health, install_diagnostics, judgment
from app import resolve, user_info, user_symptoms, vpn_monitor, vpn_tunnel_detect, winproc


def quiet(*args, **kwargs):
    pass


class ReleaseSafety(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.use = stack.enter_context
        self.tmp = Path(self.use(tempfile.TemporaryDirectory()))
        self.use(patch.dict(os.environ, {
            "F5_VPN_FAULT_SIM": "1", "LOCALAPPDATA": str(self.tmp),
            "PROGRAMDATA": str(self.tmp), "USERPROFILE": str(self.tmp),
        }))
        self.use(patch.object(user_info, "_cached", None))
        self.use(patch.object(user_info, "_session_case_confirmed", False))
        self.use(patch.object(diag_context, "_CTX", diag_context.DiagContext()))
        self.use(patch.object(os, "startfile", create=True))
        self.use(patch("app.reinstall_debug.dbg"))
        self.use(patch.object(diagnose, "_COMPONENT_CACHE", None))
        for name in ("subprocess.Popen", "subprocess.run", "os.system",
                     "socket.create_connection", "socket.getaddrinfo",
                     "urllib.request.urlopen", "app.diagnose.urlopen"):
            self.use(patch(name, side_effect=AssertionError("외부 호출 금지 " + name)))

    def test_all_user_symptoms_no_repair_on_insufficient_data(self):
        choices = [s for s in user_symptoms.SYMPTOMS if s.user_visible] + [user_symptoms.FULL_SCAN]
        self.assertEqual(13, len(choices))
        for symptom in choices:
            self.assertFalse(set(symptom.check_ids) - set(diagnose.CHECKS))
            for status in ("unknown", "skip", "info", "ok"):
                with self.subTest(symptom=symptom.id, status=status):
                    results = [diagnose.CheckResult(k, k, status, "") for k in symptom.check_ids]
                    r = diagnose.DiagnosisReport(symptom.id, symptom.title, results)
                    self.assertFalse([a for a in judgment.judge(r).advice if a.action_id != "collect_logs"])

    def exercise_devices(self, *, hw=True, sstp="Started", missing=False):
        rows = []
        for name, hwid, token in diagnose._EXPECTED_MINIPORTS:
            if missing and "(PPTP)" in name:
                continue
            state = sstp if "(SSTP)" in name else "Started"
            row = (f"Instance ID: SWD\\MSRRAS\\{token.upper()}\n"
                   f"Device Description: {name}\nStatus: {state}\n")
            if hw:
                row += f"Hardware IDs:\n    {hwid.upper()}\n"
            rows.append(row)
        payload = "\n".join(rows)
        proc = SimpleNamespace(returncode=0, stdout=payload.encode(), stderr=b"")
        self.use(patch.object(diagnose, "_run", return_value=(0, payload)))
        self.use(patch.object(winproc, "run_silent", return_value=proc))
        remove = self.use(patch.object(actions, "_remove_selected_miniports", return_value=([], [], [], False)))
        scan = self.use(patch.object(actions, "_scan_and_verify_miniports", return_value=actions.ActionResult(True)))
        result = diagnose.check_wan_miniport_hint()
        report = diagnose.DiagnosisReport("stuck_initializing", "init", [result])
        actions.repair_wan_miniports(quiet)
        return result, remove, scan, [a.action_id for a in judgment.judge(report).advice]

    def test_all_healthy_no_deletion(self):
        result, remove, scan, advice = self.exercise_devices()
        self.assertEqual("ok", result.status)
        self.assertNotIn("repair_wan_miniport", advice)
        remove.assert_not_called()
        scan.assert_not_called()

    def test_missing_only_rescan(self):
        _, remove, scan, advice = self.exercise_devices(missing=True)
        self.assertIn("repair_wan_miniport", advice)
        remove.assert_not_called()
        scan.assert_called_once()

    def test_ipv6_is_not_a_duplicate_of_ip_without_hardware_ids(self):
        result, remove, _, advice = self.exercise_devices(hw=False)
        remove.assert_not_called()
        self.assertNotIn("repair_wan_miniport", advice)
        self.assertIn(result.status, ("ok", "unknown"))

    def test_unreadable_device_state_cannot_authorize_removal(self):
        _, remove, _, advice = self.exercise_devices(sstp="Unknown")
        remove.assert_not_called()
        self.assertNotIn("repair_wan_miniport", advice)

    def test_disabled_device_not_auto_removed(self):
        _, remove, _, _ = self.exercise_devices(sstp="Disabled")
        remove.assert_not_called()

    def test_query_error_is_not_evidence_of_disconnect(self):
        v = vpn_tunnel_detect
        api = MagicMock()
        def enum(buf, size, count):
            count._obj.value = 1
            size._obj.value = ctypes.sizeof(v.RASCONN)
            if buf is None:
                return v.ERROR_BUFFER_TOO_SMALL
            buf[0].szEntryName = "F5 VPN"
            buf[0].szDeviceName = "F5 Networks VPN Adapter"
            return 0
        api.RasEnumConnectionsW.side_effect = enum
        api.RasGetConnectStatusW.return_value = 5
        api.RasGetProjectionInfoW.return_value = 5
        self.use(patch.object(v, "_load_ras", return_value=api))
        sessions, err = v._enum_ras_connections_native()
        probe = v.classify_sessions(sessions or [], adapter_installed=True, process_ok=True,
                                    user_host="", adapters=[], ras_error=err)
        self.use(patch.object(vpn_monitor, "_last_probe_detail", return_value=probe))
        report = diagnose.DiagnosisReport("post_disconnect_net", "post", [
            diagnose.check_vpn_tunnel_state(), diagnose.check_dns_public()])
        live, _ = judgment.post_disconnect_live_state_allowed(report, "flush_dns")
        self.assertEqual(("unknown", False), (probe.state, live))

    def test_backup_failure_prevents_reset(self):
        self.use(patch.object(actions, "_collect_and_save_net_backup", return_value=(False, None, "fixture")))
        command = self.use(patch.object(actions, "_run"))
        self.assertFalse(actions.netsh_reset(quiet).ok)
        command.assert_not_called()

    def test_invalid_installer_cannot_trigger_uninstall(self):
        f = self.tmp / "example.exe"
        f.write_text("not an executable", encoding="ascii")
        self.use(patch.object(edge_install, "_authenticode", return_value=("NotSigned", "", "", "")))
        self.use(patch.object(install_diagnostics, "read_security_event_xml", return_value=("", False)))
        self.use(patch.object(edge_install, "take_pending_installer", return_value=f))
        remove = self.use(patch.object(actions, "remove_edge_client", return_value=actions.ActionResult(False, "fixture")))
        actions.reinstall_edge_client(quiet)
        remove.assert_not_called()

    def test_vpn_503_cannot_be_a_clear_result(self):
        self.use(patch.object(resolve, "resolve_vpn_fqdn", return_value=("vpn.example.test", "user")))
        url = "https://vpn.example.test/"
        self.use(patch.object(diagnose, "urlopen", side_effect=urllib.error.HTTPError(url, 503, "fixture", {}, None)))
        result = diagnose.check_https_vpn()
        report = diagnose.DiagnosisReport("login_page_fail", "login", [result])
        self.assertNotEqual("N", judgment.screen_kind(report))
        self.assertFalse([a for a in judgment.judge(report).advice if a.action_id != "collect_logs"])

    def test_last_200_not_described_as_redirect_code(self):
        self.use(patch.object(resolve, "resolve_vpn_fqdn", return_value=("vpn.example.test", "user")))
        response = MagicMock()
        response.__enter__.return_value.status = 200
        response.__enter__.return_value.geturl.return_value = "https://vpn.example.test/my.logout.php3?errorcode=19"
        self.use(patch.object(diagnose, "urlopen", return_value=response))
        result = diagnose.check_https_vpn()
        self.assertFalse(result.facts.get("https_stage") == "redirect" and result.facts.get("http_code") == "200")

    def test_403_and_503_are_not_proof_of_access(self):
        self.use(patch.object(diagnose, "_user_target", return_value=("intranet.example.test", 443, True, False)))
        self.use(patch.object(diagnose, "_route_snapshot", return_value=("split", "", "", False, False, "connected")))
        for code in (403, 503):
            opener = MagicMock()
            url = "https://intranet.example.test/"
            opener.open.side_effect = urllib.error.HTTPError(url, code, "fixture", {}, None)
            with patch.object(urllib.request, "build_opener", return_value=opener):
                ok, detail, status, _ = dest_test._http_get(url, use_tls=True)
            probe = dest_test.DestTestResult("intranet.example.test", 443, True, "", True, "",
                                              tls_ok=True, https_ok=ok, https_detail=detail,
                                              http_status=status, protocol="https")
            with patch.object(dest_test, "test_destination", return_value=probe):
                for checker in (diagnose.check_https_public, diagnose.check_https_user_target):
                    with self.subTest(code=code, checker=checker.__name__):
                        self.assertNotEqual("ok", checker().status)

    def test_port_is_not_part_of_the_dns_name(self):
        address = "vpn.example.test:8443"
        self.assertTrue(user_info.validate_vpn_domain(address)[0])
        self.use(patch.object(user_info, "is_session_case_confirmed", return_value=True))
        self.use(patch.object(resolve, "get_user_info", return_value=user_info.UserCaseInfo(vpn_domain=address)))
        dns = self.use(patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.0.2.1", 8443))]))
        diagnose.check_dns_vpn()
        self.assertEqual("vpn.example.test", dns.call_args.args[0])

    def test_proxy_read_denied_is_not_ok(self):
        import winreg
        self.use(patch.object(winreg, "OpenKey", return_value=MagicMock()))
        self.use(patch.object(winreg, "QueryValueEx", side_effect=PermissionError()))
        self.use(patch.object(diagnose, "_run", return_value=(1, "unavailable")))
        self.assertNotEqual("ok", diagnose.check_proxy_settings().status)

    def test_mismatch_withholds_tunnel_route_judgment(self):
        diag_context.set_vpn_link_answer("connected")
        self.use(patch.object(vpn_monitor, "probe_vpn_tunnel_state", return_value=("disconnected", [])))
        route = MagicMock(return_value=diagnose.CheckResult("routing_default", "route", "suspect", "fixture"))
        self.use(patch.dict(diagnose.CHECKS, {"routing_default": route}))
        report = diagnose.run_diagnosis("no_internet_after", "net", ["vpn_tunnel_state", "routing_default"])
        self.assertFalse(any(r.id == "routing_default" and r.status == "suspect" for r in report.results))

    def test_otp_success_does_not_indicate_failure(self):
        self.assertFalse(diagnose._auth_category("OTP verification succeeded, error=0"))

    def analyze(self, contents):
        (self.tmp / "F5_Report_fixture.html").write_text(contents, encoding="utf-8")
        return f5_log_parse.analyze_logs_detailed(search_roots=[self.tmp], issue_time=datetime(2026, 2, 21, 9, 32))

    def test_current_failure_survives_older_identical_failure(self):
        r = self.analyze("2026-02-15 12:00:00 TUNNEL_SERVER_READY_CHECK failed\nother\nother\n"
                         "2026-02-21 09:32:00 TUNNEL_SERVER_READY_CHECK failed\n")
        self.assertTrue(any(h.relevance == "current" for h in r.hits))

    def test_analysis_output_does_not_copy_adjacent_cookie(self):
        r = self.analyze("2026-02-21 09:32:00 TUNNEL_SERVER_READY_CHECK failed\nCookie: MRHSession=DEMO_VALUE\n")
        self.use(patch.object(f5_log_parse, "troubleshoot_dir", return_value=self.tmp))
        self.assertTrue(r.hits)
        self.assertNotIn(b"DEMO_VALUE", f5_log_parse.write_log_analysis(r).read_bytes())

    def test_input_masks_private_values(self):
        for field in ['{"password":"DEMO_VALUE"}', 'Authorization: Basic DEMO_VALUE',
                      'MRHSession=DEMO_VALUE', 'https://name:DEMO_VALUE@example.test/test']:
            with self.subTest(field=field):
                self.assertNotIn("DEMO_VALUE", user_info.redact_sensitive_text(field))

    def test_incomplete_report_not_successful(self):
        self.use(patch.object(actions, "_prepare_f5wininfo", return_value=self.tmp / "example.exe"))
        self.use(patch.object(actions, "_kill_f5wininfo"))
        self.use(patch.object(actions.time, "sleep"))
        self.use(patch.object(actions, "troubleshoot_dir", return_value=self.tmp))
        def fake(cmd, **kwargs):
            Path(cmd[-1]).write_text("unfinished", encoding="ascii")
            return SimpleNamespace(poll=lambda: 1, returncode=1)
        self.use(patch.object(actions.subprocess, "Popen", side_effect=fake))
        self.assertFalse(actions.collect_f5_logs(quiet).ok)

    def test_pack_excludes_unconfirmed_previous_case(self):
        user_info.save_user_info(user_info.UserCaseInfo(user_id="CASE_OLD", vpn_domain="old.example.test",
                                                       issue_time="2026-02-21 09:32"))
        user_info.clear_user_info_cache()
        user_info.clear_session_case_confirmed()
        for name in ("collect_client_info", "collect_event_logs", "collect_reliability", "collect_f5_components",
                     "collect_endpoint_detail", "collect_browser_vpn_detail", "collect_security_status",
                     "analyze_msi_failures", "collect_filtered_events", "collect_f5_logs", "analyze_f5_logs"):
            self.use(patch.object(actions, name, return_value=actions.ActionResult(True, "")))
        try:
            result = actions.collect_support_pack(quiet)
            if not result.ok and not result.message.endswith(".zip"):
                return  # 현재 사용자 확인 전 수집 자체를 보류하는 설계도 허용
            with zipfile.ZipFile(result.message) as pack:
                self.assertFalse([p for p in pack.namelist() if b"CASE_OLD" in pack.read(p)])
        finally:
            collect_session.end_collection_session()


    def test_tls_timeout_does_not_establish_certificate_fault(self):
        self.use(patch.object(resolve, "resolve_vpn_fqdn", return_value=("vpn.example.test", "user")))
        probe = dest_test.DestTestResult("vpn.example.test", 443, True, "", True, "",
                                        tls_ok=False, tls_detail="TLS 연결 실패 (timed out)")
        self.use(patch.object(dest_test, "test_destination", return_value=probe))
        result = diagnose.check_tls_vpn()
        self.assertNotEqual("verify_failed", result.facts.get("tls_cause"))

    def test_initialization_failure_is_not_a_request_to_first_connect(self):
        self.use(patch.object(vpn_monitor, "probe_vpn_tunnel_state", return_value=("disconnected", [])))
        r = diagnose.run_diagnosis("stuck_initializing", "init", ["vpn_tunnel_state"])
        self.assertFalse(any("연결한 뒤 다시 점검" in item.user_detail for item in r.results))

    def test_redirect_alone_does_not_authorize_pc_changes(self):
        r = diagnose.DiagnosisReport("login_page_fail", "login", [
            diagnose.CheckResult("https_vpn", "web", "info", "redirect",
                                 facts={"https_stage": "redirect", "http_code": "302"})])
        case = judgment.judge(r)
        self.assertFalse(case.cause_confirmed)
        self.assertFalse([a for a in case.advice if a.action_id != "collect_logs"])

    def test_server_tls_failure_never_suggests_installing_signing_certs(self):
        r = diagnose.DiagnosisReport("browser_vpn", "VPN", [
            diagnose.CheckResult("tls_vpn", "tls", "suspect", "TLS", facts={"cert_scope": "server_tls"})])
        self.assertFalse([a for a in judgment.judge(r).advice if a.action_id != "collect_logs"])

    def test_no_old_or_invalid_recovery_after_reconnect(self):
        report = diagnose.DiagnosisReport("post_disconnect_net", "post", [
            diagnose.CheckResult("vpn_tunnel_state", "VPN", "info", "off", facts={"tunnel": "disconnected"}),
            diagnose.CheckResult("dns_public", "DNS", "suspect", "lookup", facts={"dns_cause": "lookup_failed"})])
        for state in ("connected", "unknown"):
            with patch.object(vpn_monitor, "probe_vpn_tunnel_state", return_value=(state, [])):
                self.assertFalse(judgment.post_disconnect_live_state_allowed(report, "flush_dns")[0])
        self.assertFalse(judgment.execution_allowed(report, "flush_dns", stale=True)[0])
        self.assertFalse(judgment.execution_allowed(report, "flush_dns", reboot_hold={"flush_dns"})[0])

    def test_manual_idle_is_not_a_service_failure(self):
        self.assertEqual("idle_manual", health.classify_os_vpn_service("STOPPED", "MANUAL"))

    def test_home_must_not_count_skipped_checks_as_healthy(self):
        self.assertNotEqual("ok", health._home_status("skip"))


    def test_bad_internal_url_port_returns_validation_feedback(self):
        try:
            err = diag_context.set_internal_target("https://app.example.test:99999/path")
        except ValueError as exc:
            self.fail(f"UI 호출부에 예외 전달: {exc}")
        self.assertTrue(err)
        self.assertFalse(diag_context.get_diag_context().internal_host)

    def test_proxy_summary_has_no_userinfo(self):
        self.use(patch.object(dest_test, "getproxies",
                              return_value={"https": "http://user:DEMO_VALUE@proxy.example.test:8080"}))
        self.assertNotIn("DEMO_VALUE", dest_test._detect_proxy_summary("vpn.example.test", "https"))

    def test_time_matched_initialization_error_not_a_clean_summary(self):
        self.use(patch.object(diagnose, "read_client_log_excerpt", return_value="tunnel initialization failed"))
        self.use(patch.object(install_diagnostics, "current_issue_time", return_value=datetime.now().astimezone()))
        self.use(patch.object(diagnose, "_line_matches_issue", return_value=True))
        result = diagnose.check_tunnel_init_hint()
        r = diagnose.DiagnosisReport("stuck_initializing", "init", [result])
        self.assertNotEqual("N", judgment.screen_kind(r))
        self.assertFalse([a for a in judgment.judge(r).advice if a.action_id != "collect_logs"])

    def test_explicitly_unknown_connection_blocks_post_disconnect(self):
        self.use(patch.object(vpn_monitor, "probe_vpn_tunnel_state", return_value=("unknown", [])))
        target = MagicMock(return_value=diagnose.CheckResult("dns_public", "dns", "ok", "fixture"))
        self.use(patch.dict(diagnose.CHECKS, {"dns_public": target}))
        r = diagnose.run_diagnosis("post_disconnect_net", "post", ["vpn_tunnel_state", "dns_public"])
        target.assert_not_called()
        self.assertNotEqual("N", judgment.screen_kind(r))
        self.assertFalse([a for a in judgment.judge(r).advice if a.action_id != "collect_logs"])


if __name__ == "__main__":
    unittest.main()
