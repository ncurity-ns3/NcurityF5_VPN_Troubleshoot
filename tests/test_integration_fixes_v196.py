"""Regression tests for real Windows integration findings on review/v1.9.6."""

from __future__ import annotations

import unittest
from unittest.mock import patch


class DestProtocolTests(unittest.TestCase):
    def test_http_protocol_skips_tls(self) -> None:
        from app.dest_test import clear_destination_cache, test_destination

        clear_destination_cache()
        with (
            patch("app.dest_test.socket.getaddrinfo", return_value=[(None, None, None, None, ("10.1.1.1", 80))]),
            patch("app.dest_test.socket.create_connection") as mock_conn,
            patch("app.dest_test._check_tls_certificate") as mock_tls,
            patch("app.dest_test._http_get", return_value=(True, "HTTP 200", 200, "response")) as mock_http,
        ):
            mock_conn.return_value.__enter__.return_value = mock_conn.return_value
            mock_conn.return_value.__exit__.return_value = None
            result = test_destination("intranet.example.com", 80, protocol="http", use_cache=False)
        self.assertEqual(result.protocol, "http")
        self.assertTrue(result.tcp_ok)
        self.assertTrue(result.http_ok)
        self.assertIsNone(result.tls_ok)
        self.assertIsNone(result.https_ok)
        mock_tls.assert_not_called()
        mock_http.assert_called_once()
        self.assertTrue(mock_http.call_args.kwargs.get("use_tls") is False)
        url = mock_http.call_args.args[0]
        self.assertTrue(url.startswith("http://"), url)
        self.assertNotIn("WRONG_VERSION", " ".join(result.notes))

    def test_https_not_forced_when_do_https_false_on_port_80(self) -> None:
        from app.dest_test import clear_destination_cache, resolve_protocol

        self.assertEqual(resolve_protocol(protocol="http", do_https=True, port=80), "http")
        self.assertEqual(resolve_protocol(do_https=False, port=80), "tcp")
        clear_destination_cache()

    def test_scheme_over_port_in_parse(self) -> None:
        from app.diag_context import parse_user_destination

        host, port, do_https, err = parse_user_destination("http://app.example.com:443/path")
        self.assertEqual(err, "")
        self.assertEqual(host, "app.example.com")
        self.assertEqual(port, 443)
        self.assertFalse(do_https)

    def test_destination_cache_reuse(self) -> None:
        from app.dest_test import clear_destination_cache, test_destination

        clear_destination_cache()
        calls = {"n": 0}

        def _fake_getaddrinfo(*_a, **_k):
            calls["n"] += 1
            return [(None, None, None, None, ("10.2.2.2", 443))]

        with (
            patch("app.dest_test.socket.getaddrinfo", side_effect=_fake_getaddrinfo),
            patch("app.dest_test.socket.create_connection") as mock_conn,
        ):
            mock_conn.return_value.__enter__.return_value = mock_conn.return_value
            mock_conn.return_value.__exit__.return_value = None
            a = test_destination("vpn.example.com", 443, protocol="tcp")
            b = test_destination("vpn.example.com", 443, protocol="tcp")
        self.assertIs(a, b)
        self.assertEqual(calls["n"], 1)
        clear_destination_cache()


class VpnGateTests(unittest.TestCase):
    def test_no_internal_skips_dest_when_disconnected(self) -> None:
        from app.diag_context import clear_diag_context, set_internal_target, set_vpn_link_answer
        from app.diagnose import CheckResult, run_diagnosis

        clear_diag_context()
        set_vpn_link_answer("disconnected")
        set_internal_target("intranet.example.com")

        tunnel = CheckResult(
            "vpn_tunnel_state",
            "VPN 연결 상태",
            "info",
            "VPN이 연결되지 않은 것으로 보입니다.",
            "detected=disconnected",
            facts={"tunnel": "disconnected"},
        )
        adapter = CheckResult("vpn_adapter", "VPN 어댑터", "ok", "어댑터 확인", "")

        with patch.dict(
            "app.diagnose.CHECKS",
            {
                "vpn_tunnel_state": lambda _log=None: tunnel,
                "vpn_adapter": lambda _log=None: adapter,
                "internal_target_user": lambda _log=None: CheckResult(
                    "internal_target_user", "업무 시스템 주소", "ok", "입력됨", ""
                ),
                "dns_user_target": lambda _log=None: (_ for _ in ()).throw(AssertionError("dns should skip")),
                "tcp_user_target": lambda _log=None: (_ for _ in ()).throw(AssertionError("tcp should skip")),
                "https_user_target": lambda _log=None: (_ for _ in ()).throw(AssertionError("https should skip")),
                "proxy_settings": lambda _log=None: CheckResult("proxy_settings", "프록시", "ok", "ok", ""),
                "acl_admin_hint": lambda _log=None: (_ for _ in ()).throw(AssertionError("acl should skip")),
            },
            clear=False,
        ):
            report = run_diagnosis(
                "no_internal",
                "사내 시스템",
                (
                    "vpn_tunnel_state",
                    "vpn_adapter",
                    "internal_target_user",
                    "dns_user_target",
                    "tcp_user_target",
                    "https_user_target",
                    "proxy_settings",
                    "acl_admin_hint",
                ),
            )
        by_id = {r.id: r for r in report.results}
        self.assertEqual(by_id["dns_user_target"].status, "skip")
        self.assertEqual(by_id["dns_user_target"].facts.get("vpn_gate"), "disconnected")
        self.assertEqual(by_id["tcp_user_target"].status, "skip")
        self.assertEqual(by_id["https_user_target"].status, "skip")
        self.assertEqual(by_id["acl_admin_hint"].status, "skip")
        self.assertEqual(by_id["proxy_settings"].status, "ok")
        self.assertNotIn("장애", by_id["dns_user_target"].user_detail)
        clear_diag_context()

    def test_mismatch_skips_dest_and_summary_asks_reconfirm(self) -> None:
        from app.diag_context import clear_diag_context, set_vpn_link_answer
        from app.diagnose import CheckResult, run_diagnosis
        from app.judgment import judge

        clear_diag_context()
        set_vpn_link_answer("connected")
        tunnel = CheckResult(
            "vpn_tunnel_state",
            "VPN 연결 상태",
            "unknown",
            "상태가 다릅니다",
            "mismatch",
            facts={"tunnel": "disconnected", "mismatch": "yes", "user_answer": "connected"},
        )
        with patch.dict(
            "app.diagnose.CHECKS",
            {
                "vpn_tunnel_state": lambda _log=None: tunnel,
                "dns_public": lambda _log=None: (_ for _ in ()).throw(AssertionError("dns_public")),
                "https_public": lambda _log=None: (_ for _ in ()).throw(AssertionError("https_public")),
                "vpn_adapter": lambda _log=None: CheckResult("vpn_adapter", "어댑터", "ok", "ok", ""),
                "routing_default": lambda _log=None: CheckResult("routing_default", "라우팅", "ok", "ok", ""),
                "proxy_settings": lambda _log=None: CheckResult("proxy_settings", "프록시", "ok", "ok", ""),
                "internet_basic": lambda _log=None: (_ for _ in ()).throw(AssertionError("internet")),
                "policy_internet_note": lambda _log=None: (_ for _ in ()).throw(AssertionError("policy")),
            },
            clear=False,
        ):
            report = run_diagnosis(
                "no_internet_after",
                "인터넷",
                (
                    "vpn_tunnel_state",
                    "vpn_adapter",
                    "routing_default",
                    "dns_public",
                    "https_public",
                    "proxy_settings",
                    "internet_basic",
                    "policy_internet_note",
                ),
            )
        by_id = {r.id: r for r in report.results}
        self.assertEqual(by_id["dns_public"].facts.get("vpn_gate"), "mismatch")
        case = judge(report)
        self.assertIn("연결 상태", case.user_summary)
        self.assertFalse(any(a.action_id == "collect_logs" for a in case.advice))
        clear_diag_context()


class CollectLogsCopyTests(unittest.TestCase):
    def test_collect_logs_is_not_recovery_title(self) -> None:
        from app.user_symptoms import RECOVERY_ACTIONS

        spec = RECOVERY_ACTIONS["collect_logs"]
        self.assertIn("자료", spec.title)
        self.assertNotIn("복구", spec.title)
        self.assertIn("바꾸지 않습니다", spec.description)


class CsvQuoteTests(unittest.TestCase):
    def test_quoted_interface_alias_with_comma(self) -> None:
        from app.route_judge import parse_net_ip_address

        text = (
            "IPAddress,InterfaceIndex,InterfaceAlias\n"
            '192.168.0.10,12,"Ethernet, Port 1"\n'
            "10.10.10.10,58,_Common_NA_Test\n"
        )
        rows = parse_net_ip_address(text)
        self.assertEqual(len(rows), 2)
        aliases = {r.alias for r in rows}
        self.assertIn("Ethernet, Port 1", aliases)
        self.assertIn("_Common_NA_Test", aliases)


class HttpsUserTargetProtocolTests(unittest.TestCase):
    def test_check_https_user_target_uses_http_for_port_80(self) -> None:
        from app.diag_context import clear_diag_context, set_internal_target
        from app.dest_test import DestTestResult

        clear_diag_context()
        set_internal_target("http://intranet.example.com")
        fake = DestTestResult(
            host="intranet.example.com",
            port=80,
            dns_ok=True,
            dns_detail="ok",
            tcp_ok=True,
            tcp_detail="ok",
            http_ok=True,
            http_detail="HTTP 200",
            protocol="http",
        )
        with patch("app.dest_test.test_destination", return_value=fake) as mock_td:
            from app.diagnose import check_https_user_target

            result = check_https_user_target(None)
        self.assertEqual(result.status, "ok")
        self.assertEqual(mock_td.call_args.kwargs.get("protocol"), "http")
        clear_diag_context()


if __name__ == "__main__":
    unittest.main()
