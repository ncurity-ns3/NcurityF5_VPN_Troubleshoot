"""Admin-mode selectable diagnostic items (diagnose only — no remediation)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AdminItem:
    id: str
    title: str
    group: str
    kind: str  # diagnose | action (collect-only)
    target: str
    destructive: bool = False


# Diagnosis / collection only. Remediation (cert install, miniport delete, etc.) lives in 개별 도구.
ADMIN_ITEMS: list[AdminItem] = [
    AdminItem("a_install", "설치 상태 및 버전 확인", "Edge Client", "diagnose", "install_presence"),
    AdminItem("a_comp", "필수 구성 요소 파일", "Edge Client", "diagnose", "component_files"),
    AdminItem("a_svc", "F5 서비스 점검", "Edge Client", "diagnose", "f5_services"),
    AdminItem("a_sig", "설치 파일 디지털 서명", "Edge Client", "diagnose", "installer_signature"),
    AdminItem("a_cert", "Sectigo 코드 서명 인증서 체인", "Edge Client", "diagnose", "cert_sectigo_chain"),
    AdminItem("a_components", "F5 구성 요소 상세 조회", "Edge Client", "action", "collect_f5_components"),
    AdminItem("a_endpoint", "Endpoint Inspection 힌트", "Edge Client", "diagnose", "endpoint_inspect_hint"),
    AdminItem("a_endpoint_d", "Endpoint Inspection 상세 수집", "Edge Client", "action", "collect_endpoint_detail"),
    AdminItem("a_browser", "브라우저 Helper 힌트", "Edge Client", "diagnose", "browser_helper_hint"),
    AdminItem("a_browser_d", "브라우저 VPN 상세 수집", "Edge Client", "action", "collect_browser_vpn_detail"),
    AdminItem("a_dns", "공인 DNS 조회", "네트워크", "diagnose", "dns_public"),
    AdminItem("a_vpn_dns", "VPN FQDN DNS", "네트워크", "diagnose", "dns_vpn"),
    AdminItem("a_tls", "VPN HTTPS/TLS", "네트워크", "diagnose", "https_vpn"),
    AdminItem("a_proxy", "프록시 설정", "네트워크", "diagnose", "proxy_settings"),
    AdminItem("a_route", "기본 라우팅", "네트워크", "diagnose", "routing_default"),
    AdminItem("a_adapter", "VPN 가상 어댑터", "네트워크", "diagnose", "vpn_adapter"),
    AdminItem("a_osvpn", "Windows VPN 지원 서비스", "VPN 및 보안", "diagnose", "os_vpn_services"),
    AdminItem("a_auth", "인증 실패 안내(관리자)", "VPN 및 보안", "diagnose", "auth_failure_hint"),
    AdminItem("a_security", "보안 소프트웨어 힌트", "VPN 및 보안", "diagnose", "security_soft_hint"),
    AdminItem("a_sec_collect", "Windows 보안 상태 수집", "VPN 및 보안", "action", "collect_security_status"),
    AdminItem("a_msi", "MSI 설치 실패 분석", "VPN 및 보안", "action", "analyze_msi_failures"),
    AdminItem("a_log", "환경 정보 수집", "수집", "action", "collect_client_info"),
    AdminItem("a_evt", "이벤트 로그 수집", "수집", "action", "collect_event_logs"),
    AdminItem("a_evt_f", "이슈 시각 기준 이벤트", "수집", "action", "collect_filtered_events"),
    AdminItem("a_report", "F5 HTML 진단 보고서", "수집", "action", "collect_f5_logs"),
    AdminItem("a_logparse", "F5 로그 자동 분석", "수집", "action", "analyze_f5_logs"),
    AdminItem("a_pack", "진단 결과 ZIP 저장", "수집", "action", "collect_support_pack"),
    AdminItem("a_recheck", "설치 헬스 재점검", "수집", "action", "check_client_health"),
]

ADMIN_GROUPS = ["Edge Client", "네트워크", "VPN 및 보안", "수집"]
