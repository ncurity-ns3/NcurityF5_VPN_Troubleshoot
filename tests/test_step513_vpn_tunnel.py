"""STEP 5-13: F5 VPN tunnel detection accuracy (RAS/PPP vs NDIS adapter)."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _sess(**kwargs):
    from app.vpn_tunnel_detect import RASCS_Connected, RasSessionInfo

    base = dict(
        entry_name="NA Entry - vpn.example.com",
        device_name="WAN Miniport (PPPOE)",
        device_type="vpn",
        ras_state=RASCS_Connected,
        ras_state_label="Connected",
        ipv4="10.10.10.10",
        ipv6="",
        entry_device_name="",
        is_connected=True,
    )
    base.update(kwargs)
    return RasSessionInfo(**base)


def _iface(**kwargs):
    from app.vpn_tunnel_detect import AdapterAddrInfo, IF_OPER_STATUS_UP, IF_TYPE_PPP

    base = dict(
        name="NA Entry - vpn.example.com",
        description="WAN Miniport (PPPOE)",
        if_index=58,
        if_type=IF_TYPE_PPP,
        oper_status=IF_OPER_STATUS_UP,
        ipv4_addrs=["10.10.10.10"],
        ipv6_addrs=[],
    )
    base.update(kwargs)
    return AdapterAddrInfo(**base)


class TestTunnelFixtures(unittest.TestCase):
    def test_adapter_down_but_f5_ppp_up_is_connected(self) -> None:
        """Real-world case: F5 NDIS adapter Disconnected, PPP ifIndex up with IP."""
        from app.vpn_tunnel_detect import probe_f5_tunnel

        # NDIS "F5 Networks VPN Adapter" is NOT in adapters as Up — only PPP
        adapters = [
            _iface(
                name="F5 Networks VPN Adapter",
                description="F5 Networks VPN Adapter",
                if_index=7,
                if_type=6,
                oper_status=2,  # down/disconnected
                ipv4_addrs=[],
            ),
            _iface(),
        ]
        r = probe_f5_tunnel(
            user_host="vpn.example.com",
            adapter_installed=True,
            _sessions=[
                _sess(
                    entry_name="_Common_NA_Jmyeon_Test - vpn.example.com",
                    device_name="WAN Miniport (PPPOE)",
                    entry_device_name="F5 Networks VPN Adapter",
                )
            ],
            _adapters=adapters,
            _process_ok=True,
        )
        self.assertEqual(r.state, "connected")
        self.assertTrue(r.tunnel_connected)
        self.assertEqual(r.adapter_ip, "10.10.10.10")
        self.assertIn("ras_device_marker", r.f5_reason)
        self.assertIn("F5 Networks VPN Adapter", r.f5_reason)

    def test_installed_but_no_ras_is_disconnected(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            user_host="vpn.example.com",
            adapter_installed=True,
            _sessions=[],
            _adapters=[],
            _process_ok=True,
        )
        self.assertEqual(r.state, "disconnected")
        self.assertFalse(r.tunnel_connected)

    def test_ras_api_failure_is_unknown(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            adapter_installed=True,
            _sessions=[],
            _adapters=[],
            _process_ok=True,
            _ras_error="RasEnumConnectionsW rc=87",
        )
        self.assertEqual(r.state, "unknown")
        self.assertIsNone(r.tunnel_connected)

    def test_process_only_not_connected(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            adapter_installed=True,
            _sessions=[],
            _adapters=[],
            _process_ok=True,
        )
        self.assertNotEqual(r.state, "connected")

    def test_third_party_vpn_not_f5(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            adapter_installed=True,
            _sessions=[
                _sess(
                    entry_name="Cisco AnyConnect",
                    device_name="Cisco AnyConnect Secure Mobility Client Virtual Miniport",
                    entry_device_name="Cisco AnyConnect",
                    ipv4="10.20.30.40",
                )
            ],
            _adapters=[
                _iface(
                    name="Cisco AnyConnect",
                    description="Cisco AnyConnect Secure Mobility Client Virtual Miniport",
                    ipv4_addrs=["10.20.30.40"],
                )
            ],
            _process_ok=False,
        )
        self.assertEqual(r.state, "disconnected")
        self.assertFalse(r.tunnel_connected)

    def test_multiple_vpn_prefers_user_host_f5(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            user_host="jmyeon.ncurity.com",
            adapter_installed=True,
            _sessions=[
                _sess(
                    entry_name="OtherCorp VPN - other.example.com",
                    device_name="F5 Networks VPN Adapter",
                    ipv4="10.1.1.1",
                ),
                _sess(
                    entry_name="NA - jmyeon.ncurity.com",
                    device_name="F5 Networks VPN Adapter",
                    ipv4="10.10.10.10",
                ),
            ],
            _adapters=[
                _iface(name="NA - jmyeon.ncurity.com", ipv4_addrs=["10.10.10.10"]),
                _iface(name="OtherCorp VPN - other.example.com", ipv4_addrs=["10.1.1.1"]),
            ],
            _process_ok=True,
        )
        self.assertEqual(r.state, "connected")
        self.assertEqual(r.adapter_ip, "10.10.10.10")
        self.assertIn("jmyeon.ncurity.com", r.ras_entry_name)

    def test_different_network_access_name(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r = probe_f5_tunnel(
            user_host="vpn.contoso.com",
            adapter_installed=True,
            _sessions=[
                _sess(
                    entry_name="Corp Access - vpn.contoso.com",
                    device_name="F5 Networks VPN Adapter",
                    device_type="vpn",
                    ipv4="192.168.100.50",
                )
            ],
            _adapters=[_iface(name="Corp Access - vpn.contoso.com", ipv4_addrs=["192.168.100.50"])],
            _process_ok=True,
        )
        self.assertEqual(r.state, "connected")
        self.assertEqual(r.adapter_ip, "192.168.100.50")

    def test_no_stale_cache_between_probes(self) -> None:
        from app.vpn_tunnel_detect import probe_f5_tunnel

        r1 = probe_f5_tunnel(
            adapter_installed=True,
            _sessions=[_sess(device_name="F5 Networks VPN Adapter")],
            _adapters=[_iface()],
            _process_ok=True,
            user_host="vpn.example.com",
        )
        self.assertEqual(r1.state, "connected")
        r2 = probe_f5_tunnel(
            adapter_installed=True,
            _sessions=[],
            _adapters=[],
            _process_ok=True,
            user_host="vpn.example.com",
        )
        self.assertEqual(r2.state, "disconnected")

    def test_monitor_unknown_does_not_count_disconnect(self) -> None:
        from unittest.mock import patch

        from app import vpn_monitor
        from app.vpn_tunnel_detect import TunnelProbeResult

        seq = [
            TunnelProbeResult(state="connected", adapter_installed=True, tunnel_connected=True, adapter_ip="10.1.1.1", method="fixture"),
            TunnelProbeResult(state="unknown", adapter_installed=True, tunnel_connected=None, adapter_ip="", method="fixture"),
            TunnelProbeResult(state="connected", adapter_installed=True, tunnel_connected=True, adapter_ip="10.1.1.1", method="fixture"),
        ]
        idx = {"n": 0}

        def fake_probe(**_kwargs):
            i = min(idx["n"], len(seq) - 1)
            idx["n"] += 1
            return seq[i]

        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            vpn_monitor.set_monitor_options(seconds=30, interval=5)
            with (
                patch("app.vpn_monitor.troubleshoot_dir", return_value=Path(td)),
                patch("app.vpn_monitor.resolve_vpn_fqdn", return_value=("vpn.example.com", "user")),
                patch("app.vpn_monitor.probe_f5_tunnel", side_effect=fake_probe),
                patch("app.vpn_monitor._f5_process_running", return_value=True),
                patch("app.vpn_monitor._tcp_ms", return_value=20.0),
                patch("app.vpn_monitor.time.sleep", return_value=None),
            ):
                res = vpn_monitor.run_monitor(cancel_check=lambda: idx["n"] >= 3)
        self.assertEqual(res.disconnects, 0)
        self.assertEqual(res.reconnects, 0)


class TestLiveWindowsProbe(unittest.TestCase):
    def test_live_probe_budget(self) -> None:
        import sys
        import time

        if sys.platform != "win32":
            self.skipTest("Windows only")
        from app.vpn_tunnel_detect import probe_f5_tunnel

        t0 = time.perf_counter()
        r = probe_f5_tunnel(budget_sec=3.0)
        elapsed = (time.perf_counter() - t0) * 1000
        self.assertLessEqual(elapsed, 3500, f"probe too slow: {elapsed:.0f}ms state={r.state}")
        self.assertIn(r.state, ("connected", "disconnected", "unknown"))
        self.assertTrue(r.evidence)
        print(f"\n[LIVE] state={r.state} elapsed_ms={elapsed:.1f} method={r.method} ip={r.adapter_ip!r}")


if __name__ == "__main__":
    unittest.main()
