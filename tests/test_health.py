"""Unit tests for Home health check integration with f5_components."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.f5_components import (
    STATUS_INFO,
    STATUS_INSTALLED,
    STATUS_NOT_INSTALLED,
    STATUS_UNKNOWN,
    ComponentInfo,
)
from app.health import check_edge_client_health


def _base_components(**overrides: ComponentInfo) -> list[ComponentInfo]:
    comps: dict[str, ComponentInfo] = {
        "Base Controls": ComponentInfo("Base Controls", True, STATUS_INSTALLED, "7272.2026.811.1912"),
        "Network Access": ComponentInfo(
            "Network Access", True, STATUS_INSTALLED, "7272.2026.811.1912", service="urvpndrv",
            service_status="설치됨 (RUNNING / 시작유형: MANUAL)",
        ),
        "Application Tunnels": ComponentInfo("Application Tunnels", True, STATUS_INSTALLED, "7272.2026.811.1912"),
        "Endpoint Security": ComponentInfo("Endpoint Security", True, STATUS_INSTALLED, "7272.2026.811.1912"),
        "OPSWAT Integration Libraries": ComponentInfo(
            "OPSWAT Integration Libraries", True, STATUS_INSTALLED, "7090.2026.818.2041"
        ),
        "Component Installer": ComponentInfo(
            "Component Installer", True, STATUS_INSTALLED, "7272.2026.811.1912",
            service="F5 Networks Component Installer",
            service_status="설치됨 (RUNNING / 시작유형: AUTO)",
        ),
        "Windows Logon Integration": ComponentInfo(
            "Windows Logon Integration", True, STATUS_INSTALLED, "7215.2023.825.1503",
            service="F5PrelogonHelperService64",
            service_status="설치됨 (RUNNING / 시작유형: AUTO)",
        ),
        "BIG-IP Edge Client": ComponentInfo(
            "BIG-IP Edge Client", True, STATUS_INSTALLED, "7272.2026.811.1912",
            reason="실행 파일 확인(f5fpclientW.exe); Uninstall 등록(BIG-IP Edge Client)",
        ),
        "BIG-IP Edge Client COM API": ComponentInfo(
            "BIG-IP Edge Client COM API", True, STATUS_INSTALLED, "7272.2026.811.1912"
        ),
        "DNS Relay Proxy": ComponentInfo(
            "DNS Relay Proxy", True, STATUS_INSTALLED, "7272.2026.811.1912",
            service="F5FltSrv",
            service_status="F5FltSrv: 설치됨 (RUNNING / 시작유형: AUTO) / 드라이버 F5FltDrv: 설치됨 (RUNNING / 시작유형: MANUAL)",
        ),
        "Traffic Control": ComponentInfo(
            "Traffic Control", True, STATUS_INSTALLED, "7272.2026.811.1912",
            service="F5TrafficSrv",
            service_status="F5TrafficSrv: 설치됨 (RUNNING / 시작유형: AUTO) / 드라이버 f5ipfw: 설치됨 (STOPPED / 시작유형: MANUAL)",
        ),
        "Browser Helper": ComponentInfo(
            "Browser Helper", False, STATUS_UNKNOWN, "7272.2026.811.1912",
            reason="전용 Browser Helper(F5NetworksSSO.exe) 미확인; f5_mini_browser.exe, HKCR\\f5-vpn만 확인되어 단독 설치 여부 확인 불가",
        ),
        "삭제 잔존 (Conflict.*)": ComponentInfo(
            "삭제 잔존 (Conflict.*)", False, STATUS_INFO, note="22개",
            reason="Downloaded Program Files 내 Conflict.* 22개 (참고 정보)",
        ),
    }
    comps.update(overrides)
    return list(comps.values())


class TestHealthIntegration(unittest.TestCase):
    def _run(self, comps, os_svc=("RUNNING", "AUTO"), adapter=(True, "OK"), miniport_status="ok"):
        from app.diagnose import CheckResult

        miniport = CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            miniport_status,
            "WAN Miniport 상태",
            evidence=["WAN Miniport (IP): 존재 | 상태: 시작됨 | 오류 코드: 없음"],
        )
        with (
            patch("app.f5_components.collect_components", return_value=comps),
            patch("app.health._service_info", return_value=os_svc),
            patch("app.diagnose._service_info", return_value=os_svc),
            patch("app.health._vpn_adapter_ok", return_value=adapter),
            patch("app.diagnose._vpn_adapter_ok", return_value=adapter),
            patch("app.diagnose.check_wan_miniport_hint", return_value=miniport),
        ):
            return check_edge_client_health()

    def test_healthy_with_conflicts_and_browser_helper_unknown(self) -> None:
        res = self._run(_base_components())
        self.assertEqual(res.status, "Healthy")
        labels = [i.label for i in res.items]
        self.assertEqual(
            labels,
            [
                "Edge Client 설치",
                "필수 구성 요소",
                "F5 서비스 동작",
                "OS VPN 서비스",
                "VPN 어댑터",
                "Windows VPN 연결 장치",
            ],
        )
        for item in res.items:
            self.assertTrue(item.evidence, f"{item.label} should include evidence details")

    def test_optional_components_missing_in_custom_package_still_healthy(self) -> None:
        comps = _base_components(**{
            "DNS Relay Proxy": ComponentInfo(
                "DNS Relay Proxy", False, STATUS_NOT_INSTALLED,
                service="F5FltSrv", service_status="미설치",
            ),
            "Windows Logon Integration": ComponentInfo(
                "Windows Logon Integration", False, STATUS_NOT_INSTALLED,
                service="F5PrelogonHelperService64", service_status="미설치",
            ),
        })
        res = self._run(comps)
        self.assertEqual(res.status, "Healthy")

    def test_required_component_missing_is_unhealthy(self) -> None:
        comps = _base_components(**{
            "Network Access": ComponentInfo("Network Access", False, STATUS_NOT_INSTALLED),
        })
        res = self._run(comps)
        self.assertEqual(res.status, "Unhealthy")
        by_label = {i.label: i for i in res.items}
        self.assertEqual(by_label["필수 구성 요소"].status, "fail")

    def test_required_auto_service_stopped_is_unhealthy(self) -> None:
        comps = _base_components(**{
            "Component Installer": ComponentInfo(
                "Component Installer", True, STATUS_INSTALLED, "7272.2026.811.1912",
                service="F5 Networks Component Installer",
                service_status="설치됨 (STOPPED / 시작유형: AUTO)",
            ),
        })
        res = self._run(comps)
        self.assertEqual(res.status, "Unhealthy")
        by_label = {i.label: i for i in res.items}
        self.assertEqual(by_label["F5 서비스 동작"].status, "fail")

    def test_optional_installed_service_stopped_is_warning(self) -> None:
        comps = _base_components(**{
            "DNS Relay Proxy": ComponentInfo(
                "DNS Relay Proxy", True, STATUS_INSTALLED, "7272.2026.811.1912",
                service="F5FltSrv",
                service_status="F5FltSrv: 설치됨 (STOPPED / 시작유형: AUTO)",
            ),
        })
        res = self._run(comps)
        self.assertEqual(res.status, "Warning")
        by_label = {i.label: i for i in res.items}
        self.assertEqual(by_label["F5 서비스 동작"].status, "warn")

    def test_required_component_unknown_returns_unknown(self) -> None:
        comps = _base_components(**{
            "Application Tunnels": ComponentInfo(
                "Application Tunnels", False, STATUS_UNKNOWN,
                reason="COM 등록만 존재하고 TunnelServer 실행 파일 미확인",
            ),
        })
        res = self._run(comps)
        self.assertEqual(res.status, "Unknown")
        by_label = {i.label: i for i in res.items}
        self.assertEqual(by_label["필수 구성 요소"].status, "unknown")

    def test_collect_components_exception_returns_unknown(self) -> None:
        with patch("app.f5_components.collect_components", side_effect=RuntimeError("boom")):
            res = check_edge_client_health()
        self.assertEqual(res.status, "Unknown")
        self.assertEqual(res.items[0].status, "unknown")

    def test_os_service_error_and_adapter_error_return_unknown(self) -> None:
        res = self._run(
            _base_components(),
            os_svc=("ERROR", ""),
            adapter=(False, "확인 실패 (access denied)"),
        )
        self.assertEqual(res.status, "Unknown")
        by_label = {i.label: i for i in res.items}
        self.assertEqual(by_label["OS VPN 서비스"].status, "unknown")
        self.assertEqual(by_label["VPN 어댑터"].status, "unknown")


if __name__ == "__main__":
    unittest.main()
