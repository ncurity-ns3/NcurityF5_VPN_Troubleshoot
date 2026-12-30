"""End-user symptom catalog + shared recovery action mapping (STEP 5-6)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RecoveryActionSpec:
    """Reusable recovery action mapped to existing actions.ACTIONS steps."""

    id: str
    title: str
    description: str
    caution: str
    steps: tuple[str, ...]
    requires_confirm: bool = False
    needs_installer: bool = False
    needs_reboot: bool = False
    recheck_symptom: bool = True
    destructive: bool = False
    # Ask before running without changing the advice. judgment.py reads requires_confirm
    # as "recommend only when the state is confirmed", so it cannot be used for that.
    confirm_before_run: bool = False

    @property
    def asks_before_run(self) -> bool:
        return self.requires_confirm or self.confirm_before_run


RECOVERY_ACTIONS: dict[str, RecoveryActionSpec] = {
    "reinstall_edge_client": RecoveryActionSpec(
        id="reinstall_edge_client",
        title="VPN 프로그램 다시 설치",
        description="설치된 VPN 프로그램을 삭제한 뒤, 선택한 설치 파일로 다시 설치해요.",
        caution="작업 중 VPN 연결이 끊어져요. 회사에서 받은 설치 파일인지 확인한 뒤 진행해 주세요.",
        steps=("reinstall_edge_client",),
        requires_confirm=True,
        needs_installer=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "launch_installer": RecoveryActionSpec(
        id="launch_installer",
        title="VPN 프로그램 설치",
        description="회사에서 받은 설치 파일을 선택해 VPN 프로그램을 설치해요.",
        caution="회사에서 받은 설치 파일인지 확인한 뒤 진행해 주세요.",
        steps=("launch_verified_installer",),
        requires_confirm=True,
        needs_installer=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "restart_f5_processes": RecoveryActionSpec(
        id="restart_f5_processes",
        title="VPN 프로그램 다시 시작",
        description="실행 중인 VPN 프로그램을 종료한 뒤 다시 시작해요.",
        caution="VPN에 연결되어 있다면 연결이 잠시 끊어져요.",
        steps=("restart_f5_processes",),
        requires_confirm=False,
        confirm_before_run=True,
        recheck_symptom=True,
        destructive=False,
    ),
    "restart_f5_services": RecoveryActionSpec(
        id="restart_f5_services",
        title="VPN 관련 서비스 다시 시작",
        description="VPN 프로그램이 사용하는 Windows 서비스를 다시 시작해요.",
        caution="작업 중 VPN 연결이 끊어질 수 있어요. 사용 안 함으로 설정된 서비스는 바꾸지 않아요.",
        steps=("restart_f5_services",),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=False,
    ),
    "restart_vpn_services": RecoveryActionSpec(
        id="restart_vpn_services",
        title="Windows VPN 기능 다시 시작",
        description="Windows에서 VPN 연결을 지원하는 기능을 다시 시작해요.",
        caution="작업 중 VPN 연결과 원격 연결이 잠시 끊어질 수 있어요. 사용 안 함으로 설정된 기능은 바꾸지 않아요.",
        steps=("restart_vpn_services",),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=False,
    ),
    "repair_wan_miniport": RecoveryActionSpec(
        id="repair_wan_miniport",
        title="VPN 연결 장치 복구",
        description="VPN 연결에 필요한 Windows 장치를 확인하고, 빠졌거나 오류가 있는 장치를 다시 준비해요.",
        caution="작업 중 VPN 연결이 잠시 끊어질 수 있어요. 작업이 끝날 때까지 프로그램을 종료하지 마세요.",
        steps=("repair_wan_miniports",),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "install_root_certs": RecoveryActionSpec(
        id="install_root_certs",
        title="설치 파일 확인용 인증서 설치",
        description="VPN 설치 파일의 서명을 확인하는 데 필요한 인증서를 Windows에 추가해요.",
        caution="Windows에 인증서를 추가해요. 기존 인증서는 삭제하지 않아요.",
        steps=("install_root_certs",),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "flush_dns": RecoveryActionSpec(
        id="flush_dns",
        title="주소 조회 정보 정리",
        description="사이트 주소를 찾을 때 사용하는 임시 저장 정보를 정리해요.",
        caution="인터넷 연결은 끊기지 않아요.",
        steps=("flush_dns",),
        requires_confirm=False,
        confirm_before_run=True,
        recheck_symptom=True,
        destructive=False,
    ),
    "netsh_reset": RecoveryActionSpec(
        id="netsh_reset",
        title="네트워크 초기화",
        description="현재 네트워크 설정을 백업한 뒤 Windows 네트워크 설정을 초기화해요.",
        caution=(
            "직접 지정한 IP 주소, 주소 조회 설정, 프록시 설정이 바뀔 수 있고 원격지원 연결이 끊길 수 있어요. "
            "설정을 자동으로 되돌린다고 보장할 수 없으며, 적용하려면 PC를 다시 시작해야 해요."
        ),
        steps=("netsh_reset",),
        requires_confirm=True,
        needs_reboot=True,
        recheck_symptom=False,
        destructive=True,
    ),
    "run_sfc": RecoveryActionSpec(
        id="run_sfc",
        title="Windows 시스템 파일 검사",
        description="손상된 Windows 시스템 파일을 검사하고 복구해요.",
        caution="완료까지 몇 분에서 수십 분이 걸릴 수 있어요.",
        steps=("run_sfc",),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "run_dism_restore": RecoveryActionSpec(
        id="run_dism_restore",
        title="Windows 구성 복구",
        description="Windows 구성에 필요한 파일을 검사하고 복구해요.",
        caution="완료까지 시간이 오래 걸릴 수 있고, 인터넷 연결이 필요할 수 있어요.",
        steps=("run_dism_scan", "run_dism_restore"),
        requires_confirm=True,
        recheck_symptom=True,
        destructive=True,
    ),
    "collect_logs": RecoveryActionSpec(
        id="collect_logs",
        title="기술지원 자료 수집",
        description="담당자에게 전달할 점검 결과와 문제 발생 시각 전후의 Windows 기록을 모아요. PC 설정은 바꾸지 않아요.",
        caution=(
            "자료 수집에 몇 분이 걸릴 수 있어요. 제조사 원본 보고서와 Windows 기록에는 "
            "사용자 이름, IP 주소, 사내 주소, 세션 정보가 포함될 수 있어요."
        ),
        steps=("collect_f5_logs", "collect_filtered_events"),
        requires_confirm=False,
        recheck_symptom=False,
        destructive=False,
    ),
}


def vpn_connection_state(report: object | None) -> str:
    """Return connected, disconnected, or unknown from the diagnosis result."""
    if report is None:
        return "unknown"
    for result in getattr(report, "results", ()) or ():
        if getattr(result, "id", "") != "vpn_tunnel_state":
            continue
        facts = getattr(result, "facts", {}) or {}
        if str(facts.get("mismatch") or "") == "yes":
            return "unknown"
        state = str(facts.get("tunnel") or "")
        if state in ("connected", "disconnected"):
            return state
        return "unknown"
    return "unknown"


def recovery_caution(spec: RecoveryActionSpec, vpn_state: str = "unknown") -> str:
    """Caution text matched to the recovery and the observed VPN connection."""
    base = spec.caution
    if spec.id not in {
        "reinstall_edge_client",
        "restart_f5_processes",
        "restart_f5_services",
        "restart_vpn_services",
        "repair_wan_miniport",
    }:
        return base

    if vpn_state == "disconnected":
        disconnect = ""
    elif vpn_state == "connected":
        disconnect = (
            "작업 중 현재 VPN 연결이 끊어져요."
            if spec.id == "reinstall_edge_client"
            else "작업 중 현재 VPN 연결이 잠시 끊어질 수 있어요."
        )
    else:
        disconnect = (
            "VPN에 연결되어 있다면 작업 중 연결이 끊어져요."
            if spec.id == "reinstall_edge_client"
            else "VPN에 연결되어 있다면 작업 중 연결이 잠시 끊어질 수 있어요."
        )

    extras: list[str] = []
    if spec.id == "reinstall_edge_client":
        extras.append("회사에서 받은 설치 파일인지 확인한 뒤 진행해 주세요.")
    elif spec.id == "restart_f5_services":
        extras.append("사용 안 함으로 설정된 서비스는 바꾸지 않아요.")
    elif spec.id == "restart_vpn_services":
        extras.append("원격지원 연결이 잠시 끊어질 수 있어요.")
        extras.append("사용 안 함으로 설정된 기능은 바꾸지 않아요.")
    elif spec.id == "repair_wan_miniport":
        extras.append("다른 VPN 연결이 있다면 그 연결도 잠시 끊어질 수 있어요.")
        extras.append("작업이 끝날 때까지 프로그램을 종료하지 마세요.")

    return " ".join(part for part in (disconnect, *extras) if part)


@dataclass(frozen=True)
class Symptom:
    id: str
    group: str
    title: str
    hint: str = ""
    icon: str = "•"
    check_ids: tuple[str, ...] = field(default_factory=tuple)
    recommended_map: dict[str, tuple[str, ...]] = field(default_factory=dict)
    additional_actions: tuple[str, ...] = field(default_factory=tuple)
    recheck_ids: tuple[str, ...] = field(default_factory=tuple)
    failure_log_actions: tuple[str, ...] = ("collect_f5_logs", "collect_filtered_events")
    # UI pre-check flags
    needs_vpn_link_question: bool = False
    needs_internal_target: bool = False
    needs_access_path: bool = False
    needs_slow_scope: bool = False
    user_visible: bool = True


@dataclass(frozen=True)
class SymptomGroup:
    id: str
    title: str
    symptom_ids: tuple[str, ...]


SYMPTOM_GROUPS: list[SymptomGroup] = [
    SymptomGroup(
        id="install_exec",
        title="설치 및 프로그램 실행",
        symptom_ids=("install_update_fail", "not_running"),
    ),
    SymptomGroup(
        id="connect_auth",
        title="VPN 접속 및 인증",
        symptom_ids=("login_page_fail", "auth_fail", "stuck_initializing", "browser_vpn"),
    ),
    SymptomGroup(
        id="network_comm",
        title="VPN 연결 및 통신",
        symptom_ids=(
            "no_internet_after",
            "no_internal",
            "disconnect_reconnect",
            "slow",
            "post_disconnect_net",
        ),
    ),
    SymptomGroup(
        id="other",
        title="기타",
        symptom_ids=("other_error",),
    ),
]


SYMPTOMS: list[Symptom] = [
    Symptom(
        id="install_update_fail",
        group="install_exec",
        title="VPN 설치 또는 업데이트가 안 돼요",
        hint="설치 중 오류가 발생하거나 업데이트가 실패해요.",
        check_ids=(
            "install_presence",
            "component_files",
            "leftover_install",
            "windows_installer",
            "install_transaction",
            "install_reboot_wait",
            "install_storage",
            "msi_product_events",
            "installer_file_health",
            "installer_signature",
            "cert_sectigo_chain",
            "security_install_block",
            "admin_elevation",
            "update_fail_hint",
        ),
        recommended_map={
            "cert_sectigo_chain": ("install_root_certs", "collect_logs"),
            "install_presence": ("launch_installer", "reinstall_edge_client"),
            "component_files": ("reinstall_edge_client",),
            "msi_product_events": ("collect_logs",),
            "installer_file_health": ("collect_logs",),
        },
        additional_actions=("reinstall_edge_client", "collect_logs"),
        failure_log_actions=("analyze_msi_failures", "collect_f5_logs", "collect_filtered_events"),
    ),
    Symptom(
        id="not_running",
        group="install_exec",
        title="VPN 프로그램이 실행되지 않아요",
        hint="프로그램이 열리지 않거나 실행 후 바로 종료돼요.",
        check_ids=(
            "install_presence",
            "client_binary",
            "component_files",
            "f5_services",
            "process_runtime",
            "app_launch_crash",
            "security_install_block",
            "vpn_adapter",
        ),
        recommended_map={
            "install_presence": ("launch_installer", "reinstall_edge_client"),
            "client_binary": ("reinstall_edge_client",),
            "component_files": ("reinstall_edge_client",),
            "f5_services": ("restart_f5_services", "restart_f5_processes"),
            "vpn_adapter": ("reinstall_edge_client",),
            "app_launch_crash": ("collect_logs",),
        },
        additional_actions=("restart_f5_processes", "restart_f5_services", "reinstall_edge_client", "collect_logs"),
    ),
    # 로그인 화면 미표시 (도달성)
    Symptom(
        id="login_page_fail",
        group="connect_auth",
        title="로그인 화면이 안 떠요",
        hint="VPN에 접속해도 ID와 비밀번호를 입력하는 화면이 나타나지 않아요.",
        check_ids=(
            "vpn_fqdn_config",
            "dns_vpn",
            "tcp_vpn",
            "https_vpn",
            "tls_vpn",
            "proxy_settings",
            "error_message_hint",
        ),
        recommended_map={
            "dns_vpn": ("flush_dns",),
        },
        additional_actions=("flush_dns", "collect_logs"),
    ),
    # 인증 실패 (안내 중심 — PC 복구 자동 권장 없음)
    Symptom(
        id="auth_fail",
        group="connect_auth",
        title="로그인이 안 돼요",
        hint="로그인 화면은 보이지만 ID, 비밀번호 또는 OTP를 입력해도 로그인이 되지 않아요.",
        check_ids=(
            "auth_policy_guidance",
            "error_message_hint",
        ),
        recommended_map={},
        additional_actions=("collect_logs",),
    ),
    Symptom(
        id="stuck_initializing",
        group="connect_auth",
        title="'초기화 중' 화면에서 멈춰요",
        hint="VPN 연결이 진행되지 않고 초기화 화면에 머물러 있어요.",
        check_ids=(
            "install_presence",
            "component_files",
            "f5_services",
            "os_vpn_services",
            "wan_miniport_hint",
            "vpn_adapter",
            "vpn_tunnel_state",
            "tunnel_init_hint",
            "bigip_possible_hint",
            "error_message_hint",
        ),
        recommended_map={
            "f5_services": ("restart_f5_services",),
            "os_vpn_services": ("restart_vpn_services",),
            "wan_miniport_hint": ("repair_wan_miniport",),
            "vpn_adapter": ("reinstall_edge_client",),
            "component_files": ("reinstall_edge_client",),
        },
        additional_actions=(
            "restart_f5_processes",
            "restart_f5_services",
            "restart_vpn_services",
            "collect_logs",
            "reinstall_edge_client",
        ),
    ),
    Symptom(
        id="browser_vpn",
        group="connect_auth",
        title="VPN 연결이 안 돼요",
        hint="VPN 접속 페이지나 프로그램에서 연결을 시작할 수 없어요.",
        check_ids=(
            "install_presence",
            "component_files",
            "vpn_fqdn_config",
            "dns_vpn",
            "tcp_vpn",
            "https_vpn",
            "tls_vpn",
            "proxy_settings",
            "vpn_adapter",
            "endpoint_inspect_hint",
            "browser_helper_hint",
            "error_message_hint",
        ),
        recommended_map={
            "install_presence": ("launch_installer",),
            "component_files": ("reinstall_edge_client",),
            "dns_vpn": ("flush_dns",),
        },
        additional_actions=("restart_f5_processes", "collect_logs", "reinstall_edge_client"),
        needs_access_path=True,
    ),
    Symptom(
        id="no_internet_after",
        group="network_comm",
        title="VPN 연결 후 인터넷이 안 돼요",
        hint="VPN 연결은 됐지만 인터넷 사이트에 접속할 수 없어요.",
        check_ids=(
            "vpn_tunnel_state",
            "vpn_adapter",
            "routing_default",
            "dns_public",
            "https_public",
            "proxy_settings",
            "internet_basic",
            "policy_internet_note",
        ),
        recommended_map={
            "dns_public": ("flush_dns",),
            "vpn_adapter": ("restart_f5_services",),
        },
        additional_actions=("flush_dns", "restart_f5_processes", "collect_logs"),
        needs_vpn_link_question=True,
    ),
    Symptom(
        id="no_internal",
        group="network_comm",
        title="사내 시스템에 접속할 수 없어요",
        hint="VPN 연결은 됐지만 업무 시스템을 사용할 수 없어요.",
        check_ids=(
            "vpn_tunnel_state",
            "vpn_adapter",
            "internal_target_user",
            "dns_user_target",
            "tcp_user_target",
            "https_user_target",
            "proxy_settings",
            "acl_admin_hint",
        ),
        recommended_map={
            "dns_user_target": ("flush_dns",),
        },
        additional_actions=("flush_dns", "restart_f5_processes", "collect_logs"),
        needs_vpn_link_question=True,
        needs_internal_target=True,
    ),
    Symptom(
        id="disconnect_reconnect",
        group="network_comm",
        title="VPN이 자꾸 끊겨요",
        hint="사용 중 연결이 끊기거나 재연결이 반복돼요.",
        check_ids=(
            "vpn_tunnel_state",
            "f5_services",
            "os_vpn_services",
            "vpn_adapter",
            "proxy_settings",
            "reconnect_hint",
            "session_admin_hint",
            "error_message_hint",
        ),
        # Prefer evidence-based restart only when services are confirmed bad;
        # unknown-cause UX prioritizes monitoring + pack (see user_result).
        recommended_map={
            "f5_services": ("restart_f5_services",),
            "os_vpn_services": ("restart_vpn_services",),
        },
        additional_actions=(
            "collect_logs",
            "restart_f5_processes",
            "restart_f5_services",
            "flush_dns",
        ),
        needs_vpn_link_question=True,
    ),
    Symptom(
        id="slow",
        group="network_comm",
        title="VPN 사용 중 속도가 느려요",
        hint="VPN 사용 중 업무 처리나 인터넷 속도가 느려져요.",
        check_ids=(
            "vpn_tunnel_state",
            "vpn_adapter",
            "latency_dns",
            "latency_https",
            "latency_user_target",
            "proxy_settings",
            "routing_default",
            "slow_scope_note",
        ),
        recommended_map={},
        additional_actions=("flush_dns", "collect_logs"),
        needs_vpn_link_question=True,
        needs_internal_target=False,
        needs_slow_scope=True,
    ),
    Symptom(
        id="post_disconnect_net",
        group="network_comm",
        title="VPN 종료 후 인터넷이 안 돼요",
        hint="VPN 연결을 종료한 뒤 인터넷을 사용할 수 없어요.",
        check_ids=(
            "vpn_tunnel_state",
            "routing_default",
            "dns_public",
            "https_public",
            "proxy_settings",
            "internet_basic",
            "post_disconnect_net_hint",
        ),
        recommended_map={
            "dns_public": ("flush_dns",),
        },
        additional_actions=("restart_f5_processes", "flush_dns", "collect_logs"),
        needs_vpn_link_question=True,
    ),
    Symptom(
        id="other_error",
        group="other",
        title="기타 오류가 발생해요",
        hint="위 항목에 해당하지 않는 오류가 발생해요.",
        check_ids=(
            "error_message_hint",
            "vpn_fqdn_config",
            "dns_vpn",
            "https_vpn",
            "proxy_settings",
            "component_files",
            "vpn_adapter",
        ),
        recommended_map={
            "dns_vpn": ("flush_dns",),
            "component_files": ("reinstall_edge_client",),
            "vpn_adapter": ("reinstall_edge_client",),
        },
        additional_actions=("collect_logs", "restart_f5_processes", "flush_dns"),
    ),
    # Kept for ID compatibility — not shown in user hub
    Symptom(
        id="endpoint_check",
        group="connect_auth",
        title="PC 보안 검사를 통과하지 못해요",
        hint="백신 등 PC 보안 검사 과정에서 연결이 중단돼요.",
        check_ids=(
            "endpoint_inspect_hint",
            "f5_services",
            "component_files",
            "admin_elevation",
            "security_soft_hint",
            "error_message_hint",
        ),
        recommended_map={
            "component_files": ("reinstall_edge_client",),
            "f5_services": ("restart_f5_services",),
        },
        additional_actions=("collect_logs", "restart_f5_processes"),
        user_visible=False,
    ),
]

# Meaningful common checks for "어떤 문제인지 모르겠어요" — not a blind union.
_FULL_SCAN_CHECKS: tuple[str, ...] = (
    "install_presence",
    "component_files",
    "client_binary",
    "f5_services",
    "os_vpn_services",
    "wan_miniport_hint",
    "vpn_adapter",
    "vpn_tunnel_state",
    "proxy_settings",
    "vpn_fqdn_config",
    "dns_vpn",
    "tcp_vpn",
    "https_vpn",
    "tls_vpn",
    "dns_public",
    "https_public",
    "error_message_hint",
)

FULL_SCAN = Symptom(
    id="full_scan",
    group="full",
    title="어떤 문제인지 모르겠어요",
    hint="PC 설정을 변경하지 않고 VPN 관련 상태를 점검해요.",
    check_ids=_FULL_SCAN_CHECKS,
    recommended_map={
        "install_presence": ("launch_installer", "reinstall_edge_client"),
        "client_binary": ("reinstall_edge_client",),
        "component_files": ("reinstall_edge_client",),
        "f5_services": ("restart_f5_services",),
        "os_vpn_services": ("restart_vpn_services",),
        "wan_miniport_hint": ("repair_wan_miniport",),
        "vpn_adapter": ("reinstall_edge_client",),
        "dns_vpn": ("flush_dns",),
        "dns_public": ("flush_dns",),
    },
    additional_actions=(
        "restart_f5_processes",
        "restart_f5_services",
        "flush_dns",
        "collect_logs",
    ),
)

# Internal diagnosis for items found by the home-screen check.
# It is not listed as a symptom the user can select.
HOME_FINDINGS_ID = "home_findings"
HOME_FINDINGS_TITLE = "홈 화면에서 발견된 항목 점검"
HOME_FINDING_CHECKS: tuple[str, ...] = (
    "install_presence",
    "component_files",
    "f5_services",
    "os_vpn_services",
    "vpn_adapter",
    "wan_miniport_hint",
)
HOME_FINDINGS = Symptom(
    id=HOME_FINDINGS_ID,
    group="full",
    title=HOME_FINDINGS_TITLE,
    hint="홈 화면에서 확인이 필요했던 항목을 다시 점검해요.",
    check_ids=HOME_FINDING_CHECKS,
    recommended_map=dict(FULL_SCAN.recommended_map),
    additional_actions=FULL_SCAN.additional_actions,
    user_visible=False,
)


_SYMPTOM_ALIASES: dict[str, str] = {
    "install_fail": "install_update_fail",
    "update_fail": "install_update_fail",
    "disconnects": "disconnect_reconnect",
    "reconnect_fail": "disconnect_reconnect",
    "connect_error_msg": "other_error",
    "login_page_missing": "login_page_fail",
    "login_ui_fail": "login_page_fail",
}


def get_symptom(symptom_id: str) -> Symptom | None:
    if symptom_id == FULL_SCAN.id:
        return FULL_SCAN
    if symptom_id == HOME_FINDINGS_ID:
        return HOME_FINDINGS
    target = _SYMPTOM_ALIASES.get(symptom_id, symptom_id)
    for s in SYMPTOMS:
        if s.id == target:
            return s
    return None


def get_symptoms_by_group() -> list[tuple[SymptomGroup, list[Symptom]]]:
    by_id = {s.id: s for s in SYMPTOMS if s.user_visible}
    grouped: list[tuple[SymptomGroup, list[Symptom]]] = []
    for grp in SYMPTOM_GROUPS:
        items = [by_id[sid] for sid in grp.symptom_ids if sid in by_id]
        if items:
            grouped.append((grp, items))
    return grouped
