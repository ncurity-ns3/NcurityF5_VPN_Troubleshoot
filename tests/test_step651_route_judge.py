"""STEP 6-5-1: real Windows route parsing and redaction."""

from __future__ import annotations

import unittest


# Real F5 PPP sample shapes (ipconfig / route print / Get-NetIP*) from live Edge Client PC
_REAL_IPCONFIG = """
Windows IP Configuration

Ethernet adapter Ethernet:

   Connection-specific DNS Suffix  . :
   Description . . . . . . . . . . . : Intel(R) Ethernet Connection
   Physical Address. . . . . . . . . : 00-11-22-33-44-55
   DHCP Enabled. . . . . . . . . . . : Yes
   IPv4 Address. . . . . . . . . . . : 192.168.0.10(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.0.1
   DNS Servers . . . . . . . . . . . : 168.126.63.1

PPP adapter _Common_NA_Example_Test - vpn.example.com:

   Connection-specific DNS Suffix  . :
   Description . . . . . . . . . . . : WAN Miniport (PPPOE)
   Physical Address. . . . . . . . . :
   DHCP Enabled. . . . . . . . . . . : No
   IPv4 Address. . . . . . . . . . . : 10.10.10.10(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.255
   Default Gateway . . . . . . . . . :
   DNS Servers . . . . . . . . . . . : 10.10.1.53

Unknown adapter F5 Networks VPN:

   Media State . . . . . . . . . . . : Media disconnected
   Description . . . . . . . . . . . : F5 Networks VPN Adapter
"""

_REAL_ROUTE_SPLIT = """
===========================================================================
Interface List
 12...00 11 22 33 44 55 ......Intel(R) Ethernet Connection
 58...........................WAN Miniport (PPPOE)
  7...........................F5 Networks VPN Adapter
===========================================================================

IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.168.0.1     192.168.0.10     25
         10.0.0.0        255.0.0.0         On-link       10.10.10.10     21
        192.168.0.0    255.255.255.0         On-link      192.168.0.10    281
===========================================================================
"""

_REAL_ROUTE_FULL = """
===========================================================================
Interface List
 12...00 11 22 33 44 55 ......Intel(R) Ethernet Connection
 58...........................WAN Miniport (PPPOE)
===========================================================================

IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0        128.0.0.0         On-link       10.10.10.10      1
        128.0.0.0        128.0.0.0         On-link       10.10.10.10      1
          0.0.0.0          0.0.0.0      192.168.0.1     192.168.0.10     25
        192.168.0.0    255.255.255.0         On-link      192.168.0.10    281
===========================================================================
"""

_NETIP = """IPAddress,InterfaceIndex,InterfaceAlias
192.168.0.10,12,Ethernet
10.10.10.10,58,_Common_NA_Example_Test - vpn.example.com
"""

_NETIF = """ifIndex,InterfaceAlias,InterfaceMetric,ConnectionState
12,Ethernet,25,Connected
58,_Common_NA_Example_Test - vpn.example.com,1,Connected
"""


class TestRealWindowsRouteParsing(unittest.TestCase):
    def test_split_tunnel_and_destination_path(self) -> None:
        from app.route_judge import judge_routes

        j = judge_routes(
            dest_ip="10.20.30.40",
            tunnel_connected=True,
            tunnel_ip="10.10.10.10",
            route_text=_REAL_ROUTE_SPLIT,
            ipconfig_text=_REAL_IPCONFIG,
            netip_text=_NETIP,
            netif_text=_NETIF,
        )
        self.assertEqual(j.mode, "split")
        self.assertEqual(j.dest_path, "tunnel")
        self.assertFalse(j.query_failed)
        self.assertIn("10.10.10.10", j.vpn_ips)

    def test_full_tunnel_slash1_pair(self) -> None:
        from app.route_judge import judge_routes

        j = judge_routes(
            dest_ip="8.8.8.8",
            tunnel_connected=True,
            tunnel_ip="10.10.10.10",
            route_text=_REAL_ROUTE_FULL,
            ipconfig_text=_REAL_IPCONFIG,
            netip_text=_NETIP,
            netif_text=_NETIF,
        )
        self.assertEqual(j.mode, "full")
        self.assertEqual(j.dest_path, "tunnel")

    def test_query_failure_vs_missing(self) -> None:
        from app.route_judge import judge_routes

        failed = judge_routes(
            tunnel_connected=True,
            route_text="",
            ipconfig_text=_REAL_IPCONFIG,
            netip_text=_NETIP,
            netif_text=_NETIF,
        )
        self.assertTrue(failed.query_failed)
        self.assertEqual(failed.mode, "unknown")

        missing = judge_routes(
            tunnel_connected=False,
            route_text=(
                "Interface List\n"
                " 12...Ethernet\n"
                "IPv4 Route Table\n"
                "Active Routes:\n"
                "===========================================================================\n"
            ),
            ipconfig_text="Ethernet adapter Ethernet:\n   IPv4 Address. . . . . . . . . . . : 192.168.0.10\n",
            netip_text="",
            netif_text="",
        )
        self.assertFalse(missing.query_failed)
        self.assertEqual(missing.mode, "missing")

    def test_product_code_ignores_fault_sim_markers(self) -> None:
        from app.route_judge import judge_routes

        j = judge_routes(
            tunnel_connected=True,
            route_text=_REAL_ROUTE_SPLIT + "\nfault_sim_route=full\nfault_sim_path=missing\n",
            ipconfig_text=_REAL_IPCONFIG,
            netip_text=_NETIP,
            netif_text=_NETIF,
        )
        self.assertEqual(j.mode, "split")
        self.assertNotEqual(j.mode, "full")


class TestExpandedRedaction(unittest.TestCase):
    def test_saml_bearer_cookie_and_fragment(self) -> None:
        from app.user_info import redact_sensitive_text

        text = (
            "SAMLResponse=abc+DEF/123 Authorization: Bearer tok.en.val "
            "Cookie: session=xyz "
            "https://vpn.example.com/acs?SAMLRequest=AAAA&RelayState=home#access_token=frag"
        )
        out = redact_sensitive_text(text)
        self.assertNotIn("abc+DEF/123", out)
        self.assertNotIn("tok.en.val", out)
        self.assertNotIn("session=xyz", out)
        self.assertNotIn("frag", out)
        self.assertIn("(숨김)", out)

        url = redact_sensitive_text(
            "https://vpn.example.com/login?token=secret&next=/home#id_token=abc"
        )
        self.assertNotIn("secret", url)
        self.assertNotIn("abc", url)
        self.assertEqual(url, "https://vpn.example.com/login")

    def test_korean_password_and_reload(self) -> None:
        from app.user_info import UserCaseInfo, clear_user_info_cache, get_user_info, save_user_info
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            save_user_info(
                UserCaseInfo(
                    user_id="u",
                    vpn_domain="vpn.example.com",
                    issue_time="발생 시각 모름",
                    issue_time_unknown=True,
                    error_text="비밀번호: 한글암호!@# OTP: 998877",
                )
            )
            clear_user_info_cache()
            loaded = get_user_info()
        self.assertNotIn("한글암호", loaded.error_text)
        self.assertNotIn("998877", loaded.error_text)


if __name__ == "__main__":
    unittest.main()
