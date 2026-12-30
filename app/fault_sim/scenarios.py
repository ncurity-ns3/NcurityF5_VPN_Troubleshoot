"""Fault simulation scenario catalog (dev / regression only)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.fault_sim.state import EnvState, healthy_state


@dataclass(frozen=True)
class ScenarioExpect:
    """Expectations checked by the harness against real diagnose + recommend logic."""

    symptom_id: str
    # check_id -> expected status (subset; unspecified checks ignored)
    check_status: dict[str, str] = field(default_factory=dict)
    # Must include these recommended recovery action ids (order ignored)
    recommend_contains: tuple[str, ...] = ()
    # Must NOT recommend these (healthy PC / policy cases)
    recommend_excludes: tuple[str, ...] = ()
    # Aggregate flags
    expect_pc_issue: bool | None = None
    expect_no_destructive_recommend: bool = False
    # After recovery (if recovery_action set)
    recovery_action: str = ""
    # Expected ActionResult.status_code from mocked recovery
    expect_recovery_status: str = ""
    post_check_status: dict[str, str] = field(default_factory=dict)
    post_expect_pc_issue: bool | None = None
    post_recommend_contains: tuple[str, ...] = ()
    post_recommend_excludes: tuple[str, ...] = ()
    # Safety: recovery must not touch real OS (always true in sim)
    require_mutation_blocked: bool = True
    # Optional: monitor sequence must produce disconnect/reconnect counts
    expect_monitor_disconnects_min: int = 0
    expect_monitor_reconnects_min: int = 0


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    description: str
    build_state: Callable[[], EnvState]
    expect: ScenarioExpect
    # Optional diag_context setup
    vpn_link_answer: str = "unknown"
    access_path: str = ""
    internal_target: str = ""
    slow_scope: str = ""
    vpn_domain: str = "vpn.example.com"
    issue_time: str = ""
    error_text: str = ""
    compound: bool = False


def _base() -> EnvState:
    return healthy_state()


def _sc(
    sid: str,
    title: str,
    desc: str,
    mutator: Callable[[EnvState], None],
    expect: ScenarioExpect,
    *,
    vpn_link: str = "unknown",
    internal: str = "",
    slow_scope: str = "",
    compound: bool = False,
    issue_time: str = "",
    access_path: str = "",
    error_text: str = "",
) -> Scenario:
    def build() -> EnvState:
        st = _base()
        mutator(st)
        return st

    return Scenario(
        id=sid,
        title=title,
        description=desc,
        build_state=build,
        expect=expect,
        vpn_link_answer=vpn_link,
        internal_target=internal,
        slow_scope=slow_scope,
        compound=compound,
        issue_time=issue_time,
        access_path=access_path,
        error_text=error_text,
    )


def _mut_edge_missing(st: EnvState) -> None:
    st.edge_installed = False
    st.edge_registered = False
    st.edge_binary_present = False
    st.missing_components = [
        "Network Access",
        "Application Tunnels",
        "Component Installer",
    ]
    st.f5_ci_service = ("MISSING", "")


def _mut_binary_missing(st: EnvState) -> None:
    st.edge_installed = True
    st.edge_registered = True
    st.edge_binary_present = False


def _mut_components_missing(st: EnvState) -> None:
    st.missing_components = ["Network Access", "Application Tunnels"]


def _mut_svc_stopped(st: EnvState) -> None:
    st.f5_ci_service = ("STOPPED", "AUTO")


def _mut_svc_disabled(st: EnvState) -> None:
    st.f5_ci_service = ("STOPPED", "DISABLED")
    st.os_vpn_services["RasMan"] = ("STOPPED", "DISABLED")


def _mut_wan_missing(st: EnvState) -> None:
    st.wan_miniports = [t for t in st.wan_miniports if "SSTP" not in t[0] and "IKEv2" not in t[0]]


def _mut_wan_dup(st: EnvState) -> None:
    st.wan_miniports = list(st.wan_miniports) + [
        ("WAN Miniport (SSTP)", "Started", "SWD\\MSRRAS\\ms_sstpminiport_dup"),
        ("WAN Miniport (IKEv2)", "Started", "SWD\\MSRRAS\\ms_agilevpnminiport_dup"),
    ]


def _mut_wan_error(st: EnvState) -> None:
    fixed: list[tuple[str, str, str]] = []
    for name, status, iid in st.wan_miniports:
        if "SSTP" in name or "L2TP" in name:
            fixed.append((name, "Error", iid))
        else:
            fixed.append((name, status, iid))
    st.wan_miniports = fixed


def _mut_cert_trust(st: EnvState) -> None:
    st.certs_present = False
    st.sectigo_trust_error_evidence = True


def _mut_cert_trust_absent(st: EnvState) -> None:
    _mut_edge_missing(st)
    _mut_cert_trust(st)


def _mut_cert_persist(st: EnvState) -> None:
    _mut_cert_trust_absent(st)
    st.recovery_outcome = "persist"
    st.persist_faults = ["sectigo_trust"]


_ISSUE_TIME = "2026-12-17 05:00"
_EVENT_DATE = "2026-12-17T05:05:00+00:00"


def _event(body: str) -> str:
    return (
        "Event[1]:\n  Log Name: Application\n"
        f"  Date: {_issue_utc_stamp()}\n"
        f"  Description: {body}\n"
    )


def _security_xml(event_id: int, data: str, when: str) -> str:
    return (
        "<Event><System><Provider Name=\"Microsoft-Windows-AppLocker\"/>"
        f"<EventID>{event_id}</EventID><TimeCreated SystemTime=\"{when}\"/>"
        "</System><EventData><Data>"
        f"{data}</Data></EventData></Event>"
    )


def _issue_utc_stamp() -> str:
    from app.install_diagnostics import parse_issue_time

    when = parse_issue_time(_ISSUE_TIME, False)
    if when is None:
        return _EVENT_DATE
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _mut_other_msi(st: EnvState) -> None:
    st.msi_event_text = _event("Product: Adobe Acrobat -- Installation failed. Error 1603.")


def _mut_f5_msi(st: EnvState) -> None:
    st.msi_event_text = _event(
        "Product: F5 Networks BIG-IP Edge Client -- Installation failed. Error 1603."
    )


def _mut_dns_fail(st: EnvState) -> None:
    st.dns_vpn_ok = False
    st.tcp_vpn_ok = False
    st.tcp_vpn_mode = "fail"
    st.tls_vpn_ok = False
    st.https_vpn_ok = False


def _mut_tcp_fail(st: EnvState) -> None:
    st.tcp_vpn_ok = False
    st.tcp_vpn_mode = "refused"
    st.tls_vpn_ok = False
    st.https_vpn_ok = False


def _mut_tcp_timeout(st: EnvState) -> None:
    st.tcp_vpn_ok = False
    st.tcp_vpn_mode = "timeout"
    st.tls_vpn_ok = False
    st.https_vpn_ok = False


def _mut_tls_fail(st: EnvState) -> None:
    st.tls_vpn_ok = False
    st.https_vpn_ok = False


def _mut_https_timeout(st: EnvState) -> None:
    st.https_vpn_ok = False
    st.https_vpn_timeout = True


def _mut_http_status(code: int):
    def _m(st: EnvState) -> None:
        st.http_status = code
        # Transport OK; status embedded for dest_test / urlopen HTTPError path
        st.https_vpn_ok = True
        st.tls_vpn_ok = True

    return _m


def _mut_https_slow(st: EnvState) -> None:
    st.vpn_connected = True
    st.latency_https_ms = 3500.0
    st.latency_dns_ms = 40.0


def _mut_no_internet(st: EnvState) -> None:
    st.vpn_connected = True
    st.dns_public_ok = False
    st.tcp_public_ok = False
    st.tcp_public_mode = "fail"
    st.https_public_ok = False


def _mut_no_internal(st: EnvState) -> None:
    st.vpn_connected = True
    # Keep DNS ok so TCP check is not skipped by blocks_followup
    st.internal_dns_ok = True
    st.internal_tcp_ok = False
    st.internal_tcp_mode = "refused"
    st.internal_https_ok = False


def _mut_tunnel_fail(st: EnvState) -> None:
    st.tunnel_probe_fail = True


def _mut_reconnect(st: EnvState) -> None:
    st.vpn_connected = True
    st.f5_ci_service = ("STOPPED", "AUTO")
    # Real monitor samples: connect → drop → reconnect → drop → connect
    st.monitor_states = [
        "connected",
        "disconnected",
        "connected",
        "disconnected",
        "connected",
    ]
    st.monitor_index = 0


def _mut_post_disconnect(st: EnvState) -> None:
    st.vpn_connected = False
    st.dns_public_ok = False
    st.https_public_ok = False


def _mut_no_admin(st: EnvState) -> None:
    st.is_admin = False


def _mut_timeout(st: EnvState) -> None:
    st.command_timeouts = {"pnputil", "sc", "certutil"}


def _mut_parse_fail(st: EnvState) -> None:
    st.wan_parse_fail = True


def _mut_compound(st: EnvState) -> None:
    st.f5_ci_service = ("STOPPED", "AUTO")
    st.edge_binary_present = False
    st.dns_vpn_ok = False


def _mut_policy_false_positive(st: EnvState) -> None:
    """Healthy Edge Client but company policy blocks public HTTPS — must not urge reinstall."""
    st.vpn_connected = True
    st.https_public_ok = False
    st.dns_public_ok = True


SCENARIOS: dict[str, Scenario] = {}


def _reg(s: Scenario) -> None:
    SCENARIOS[s.id] = s


_reg(
    _sc(
        "healthy_pc",
        "정상 PC",
        "모든 구성 요소·서비스·네트워크 정상. 불필요 복구 권장 금지.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={
                "install_presence": "ok",
                "component_files": "ok",
                "cert_sectigo_chain": "ok",
                "admin_elevation": "ok",
            },
            recommend_excludes=(
                "reinstall_edge_client",
                "launch_installer",
                "repair_wan_miniport",
                "restart_f5_services",
            ),
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "edge_not_installed",
        "Edge Client 미설치",
        "설치 없음 → launch_installer 권장.",
        _mut_edge_missing,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_presence": "pc_issue"},
            recommend_contains=("launch_installer",),
            recommend_excludes=("reinstall_edge_client",),
            expect_pc_issue=True,
            recovery_action="launch_installer",
            expect_recovery_status="ok",
            post_check_status={"install_presence": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "edge_binary_missing",
        "Edge Client 실행 파일 누락",
        "등록은 있으나 f5fpclientW.exe 없음.",
        _mut_binary_missing,
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"client_binary": "pc_issue"},
            recommend_contains=("reinstall_edge_client",),
            expect_pc_issue=True,
            recovery_action="reinstall_edge_client",
            expect_recovery_status="ok",
            post_check_status={"client_binary": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "components_missing",
        "필수 구성 요소 누락",
        "Network Access / Application Tunnels 미설치.",
        _mut_components_missing,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"component_files": "pc_issue"},
            recommend_contains=("reinstall_edge_client",),
            recommend_excludes=("launch_installer",),
            expect_pc_issue=True,
            recovery_action="reinstall_edge_client",
            expect_recovery_status="ok",
            post_check_status={"component_files": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "f5_service_stopped",
        "필수 서비스 중지",
        "Component Installer STOPPED/AUTO.",
        _mut_svc_stopped,
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("restart_f5_services",),
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="ok",
            post_check_status={"f5_services": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "service_disabled",
        "서비스 비활성화",
        "DISABLED 서비스 — 임의 시작 유형 변경 없이 안내.",
        _mut_svc_disabled,
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "suspect"},
            recommend_excludes=("restart_f5_services", "restart_vpn_services", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "wan_missing",
        "WAN Miniport 누락",
        "SSTP/IKEv2 누락.",
        _mut_wan_missing,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "pc_issue"},
            recommend_contains=("repair_wan_miniport",),
            expect_pc_issue=True,
            recovery_action="repair_wan_miniport",
            expect_recovery_status="ok",
            post_check_status={"wan_miniport_hint": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "wan_duplicate",
        "WAN Miniport 중복",
        "동일 유형 중복 인스턴스.",
        _mut_wan_dup,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "suspect"},
            recommend_excludes=("repair_wan_miniport", "reinstall_edge_client", "restart_f5_services"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "wan_error",
        "WAN Miniport 오류",
        "Error 상태 장치.",
        _mut_wan_error,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "pc_issue"},
            recommend_contains=("repair_wan_miniport",),
            expect_pc_issue=True,
            recovery_action="repair_wan_miniport",
            expect_recovery_status="ok",
            post_check_status={"wan_miniport_hint": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "cert_trust_error",
        "인증서 신뢰 오류",
        "Sectigo 체인 부재 + 서명 신뢰 오류 근거.",
        _mut_cert_trust,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"cert_sectigo_chain": "pc_issue"},
            recommend_contains=("install_root_certs",),
            expect_pc_issue=True,
            recovery_action="install_root_certs",
            expect_recovery_status="ok",
            post_check_status={"cert_sectigo_chain": "ok"},
            post_expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "msi_busy_blocks_install",
        "다른 설치 작업 진행",
        "MSI 트랜잭션이 진행 중이면 설치나 재설치를 권하지 않는다.",
        lambda st: (_mut_edge_missing(st), setattr(st, "installer_busy", "busy")),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_transaction": "pc_issue", "install_presence": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "msi_busy_components",
        "설치 작업 중 구성 요소 누락",
        "구성 요소가 없어도 다른 설치가 진행 중이면 재설치하지 않는다.",
        lambda st: setattr(st, "installer_busy", "busy") or _mut_components_missing(st),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_transaction": "pc_issue", "component_files": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "msi_service_disabled",
        "Windows Installer 사용 안 함",
        "시작 유형이 사용 안 함이면 바꾸지 않고 설치를 권하지 않는다.",
        lambda st: (_mut_edge_missing(st), setattr(st, "msi_service", ("STOPPED", "DISABLED"))),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"windows_installer": "suspect"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "f5_reboot_pending",
        "F5 재부팅 대기",
        "F5 파일 변경이 재부팅을 기다리면 설치를 권하지 않는다.",
        lambda st: (
            _mut_edge_missing(st),
            st.pending_renames.append((r"C:\Program Files\F5 VPN\f5fpclientW.exe", "")),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_reboot_wait": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "other_reboot_pending",
        "다른 제품 재부팅 대기",
        "F5와 무관한 재부팅 대기는 설치 실패 원인이 아니다.",
        lambda st: (
            _mut_edge_missing(st),
            st.pending_renames.append((r"C:\Windows\Adobe\AcroRd32.exe", "")),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_reboot_wait": "info", "install_presence": "pc_issue"},
            recommend_contains=("launch_installer",),
            recommend_excludes=("reinstall_edge_client",),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "install_temp_blocked",
        "TEMP 쓰기 실패",
        "TEMP에 쓸 수 없으면 설치를 권하지 않는다.",
        lambda st: (_mut_edge_missing(st), setattr(st, "storage_problem", "temp")),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_storage": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "install_disk_low",
        "시스템 디스크 부족",
        "여유 공간이 2GB 미만이면 설치를 권하지 않는다.",
        lambda st: (_mut_edge_missing(st), setattr(st, "storage_problem", "disk")),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"install_storage": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "msi_other_product_event",
        "다른 프로그램 MSI 오류",
        "같은 시각의 다른 제품 1603은 F5 원인이 아니다.",
        _mut_other_msi,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"msi_product_events": "ok"},
            recommend_excludes=("reinstall_edge_client", "launch_installer", "collect_logs"),
            expect_pc_issue=False,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "f5_msi_event",
        "F5 MSI 오류",
        "장애 시각과 맞는 F5 설치 실패는 로그 수집만 권한다.",
        _mut_f5_msi,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"msi_product_events": "pc_issue", "install_presence": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("reinstall_edge_client", "launch_installer"),
            expect_pc_issue=True,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "f5_msi_event_untimed",
        "시각 불명 F5 MSI 이벤트",
        "장애 시각을 모르면 F5 설치 이벤트를 원인으로 단정하지 않는다.",
        _mut_f5_msi,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"msi_product_events": "info"},
            recommend_excludes=("reinstall_edge_client", "collect_logs"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "installer_file_corrupt",
        "설치 파일 손상",
        "손상된 설치 파일로는 설치를 권하지 않고 로그만 모은다.",
        lambda st: (
            _mut_edge_missing(st),
            setattr(st, "installer_access", "corrupt"),
            setattr(st, "selected_installer", r"C:\fault_sim\F5EdgeSetup.exe"),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"installer_file_health": "pc_issue"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "installer_file_denied",
        "설치 파일 접근 거부",
        "열 수 없는 설치 파일로는 설치를 권하지 않는다.",
        lambda st: (
            _mut_edge_missing(st),
            setattr(st, "installer_access", "denied"),
            setattr(st, "selected_installer", r"C:\fault_sim\F5EdgeSetup.exe"),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"installer_file_health": "pc_issue"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "customized_unsigned_installer",
        "Customized 설치 파일 서명 없음",
        "외부 서명이 없어도 인증서 설치나 오류로 단정하지 않는다.",
        lambda st: (setattr(st, "certs_present", False), setattr(st, "installer_access", "unsigned")),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={
                "installer_signature": "ok",
                "installer_file_health": "ok",
                "cert_sectigo_chain": "info",
            },
            recommend_excludes=("install_root_certs", "reinstall_edge_client", "launch_installer"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "cert_trust_persists",
        "인증서 설치 후에도 신뢰 오류",
        "같은 설치 파일의 신뢰 오류가 남으면 설치와 재설치를 권하지 않는다.",
        _mut_cert_persist,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"cert_sectigo_chain": "pc_issue", "install_presence": "pc_issue"},
            recommend_contains=("install_root_certs",),
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
            recovery_action="install_root_certs",
            expect_recovery_status="ok",
            post_check_status={"cert_sectigo_chain": "pc_issue", "install_presence": "pc_issue"},
            post_expect_pc_issue=True,
            post_recommend_contains=("collect_logs",),
            post_recommend_excludes=(
                "install_root_certs",
                "launch_installer",
                "reinstall_edge_client",
            ),
        ),
    )
)
_reg(
    _sc(
        "security_policy_block",
        "보안 정책이 F5 설치를 차단",
        "차단 기록이 있으면 정책을 바꾸지 않는다.",
        lambda st: (
            _mut_components_missing(st),
            setattr(
                st,
                "security_event_text",
                _security_xml(8004, r"C:\Program Files\F5 VPN\f5fpclientW.exe", _issue_utc_stamp()),
            ),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"security_install_block": "needs_admin", "component_files": "pc_issue"},
            recommend_excludes=(
                "launch_installer",
                "reinstall_edge_client",
                "netsh_reset",
                "run_sfc",
                "run_dism_restore",
            ),
            expect_pc_issue=True,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "security_product_present",
        "보안 프로그램만 설치됨",
        "보안 프로그램이 있다는 사실만으로 차단으로 보지 않는다.",
        lambda st: setattr(
            st,
            "security_event_text",
            _security_xml(8002, r"C:\Program Files\F5 VPN\f5fpclientW.exe", _issue_utc_stamp())
            + _security_xml(8003, r"C:\Program Files\F5 VPN\f5fpclientW.exe", _issue_utc_stamp()),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"security_install_block": "info"},
            recommend_excludes=("netsh_reset", "run_sfc", "run_dism_restore", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "security_block_absent_install",
        "미설치 상태에서 보안 차단",
        "차단이 확인되면 설치 파일 실행을 권하지 않는다.",
        lambda st: (
            _mut_edge_missing(st),
            setattr(st, "selected_installer", r"C:\fault_sim\F5EdgeSetup.exe"),
            setattr(
                st,
                "security_event_text",
                _security_xml(8004, r"C:\fault_sim\F5EdgeSetup.exe", _issue_utc_stamp()),
            ),
        ),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"security_install_block": "needs_admin", "install_presence": "pc_issue"},
            recommend_excludes=("launch_installer", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "launch_crash_module",
        "실행 직후 충돌",
        "정상 서비스는 재시작하지 않고 충돌 기록만 수집한다.",
        lambda st: (
            setattr(st, "process_running", False),
            setattr(
                st,
                "app_event_text",
                _event("Faulting application name: f5fpclientW.exe, Faulting module name: ntdll.dll"),
            ),
        ),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"app_launch_crash": "pc_issue", "f5_services": "ok", "client_binary": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("restart_f5_services", "restart_f5_processes", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "launch_security_block",
        "실행 파일 보안 차단",
        "실행 차단 기록이 있으면 서비스 재시작이나 정책 변경을 권하지 않는다.",
        lambda st: (
            setattr(st, "process_running", False),
            setattr(
                st,
                "security_event_text",
                _security_xml(1121, r"C:\Program Files\F5 VPN\f5fpclientW.exe", _issue_utc_stamp()),
            ),
        ),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"security_install_block": "needs_admin", "f5_services": "ok"},
            recommend_excludes=(
                "restart_f5_services",
                "restart_f5_processes",
                "reinstall_edge_client",
                "netsh_reset",
            ),
            expect_pc_issue=False,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "install_without_admin",
        "관리자 권한 없음",
        "권한 없음만으로 설치 실패 원인이나 삭제 작업으로 보지 않는다.",
        lambda st: setattr(st, "is_admin", False),
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"admin_elevation": "info", "install_presence": "ok"},
            recommend_excludes=("reinstall_edge_client", "launch_installer"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_dns_fail",
        "VPN 서버 DNS 조회 실패",
        "getaddrinfo 실패.",
        _mut_dns_fail,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"dns_vpn": "suspect"},
            recommend_excludes=("flush_dns", "netsh_reset", "install_root_certs", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_tcp_fail",
        "VPN 서버 TCP 연결 실패",
        "443 TCP 실패.",
        _mut_tcp_fail,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"tcp_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("install_root_certs", "reinstall_edge_client", "netsh_reset", "flush_dns"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_tls_fail",
        "VPN 서버 TLS 검증 실패",
        "TLS 검증 실패.",
        _mut_tls_fail,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"tls_vpn": "suspect", "https_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("install_root_certs", "reinstall_edge_client", "netsh_reset", "flush_dns"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_tcp_timeout",
        "VPN 서버 TCP Timeout",
        "TCP connect timeout.",
        _mut_tcp_timeout,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"tcp_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("install_root_certs", "reinstall_edge_client", "netsh_reset"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_https_timeout",
        "VPN 서버 HTTPS Timeout",
        "HTTPS 응답 timeout.",
        _mut_https_timeout,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("install_root_certs", "reinstall_edge_client", "netsh_reset", "flush_dns"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_http_403",
        "VPN 서버 HTTP 403",
        "HTTPS 계층은 도달, HTTP 403.",
        _mut_http_status(403),
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "suspect", "dns_vpn": "ok", "tcp_vpn": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("flush_dns", "netsh_reset", "install_root_certs", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_http_404",
        "VPN 서버 HTTP 404",
        "HTTPS 계층은 도달, HTTP 404.",
        _mut_http_status(404),
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "suspect", "dns_vpn": "ok", "tcp_vpn": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("flush_dns", "netsh_reset", "install_root_certs", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_http_500",
        "VPN 서버 HTTP 500",
        "HTTPS 계층은 도달, HTTP 500.",
        _mut_http_status(500),
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "suspect", "dns_vpn": "ok", "tcp_vpn": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("flush_dns", "netsh_reset", "install_root_certs", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "https_latency_slow",
        "HTTPS 응답 지연",
        "측정 지연을 모의(실대기 없음) — latency_https=info.",
        _mut_https_slow,
        ScenarioExpect(
            symptom_id="slow",
            check_status={"latency_https": "info", "latency_dns": "ok"},
            recommend_excludes=("reinstall_edge_client", "netsh_reset", "flush_dns", "restart_f5_services"),
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        slow_scope="internet_slow",
    )
)
_reg(
    _sc(
        "net_all_ok_login",
        "정상 통신 (로그인 화면 미표시 증상)",
        "DNS/TCP/TLS/HTTPS 모두 ok.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={
                "vpn_fqdn_config": "ok",
                "dns_vpn": "ok",
                "tcp_vpn": "ok",
                "https_vpn": "ok",
                "tls_vpn": "ok",
            },
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "auth_fail",
        "로그인 실패",
        "계정/정책 — PC 복구 자동 권장 없음.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="auth_fail",
            recommend_excludes=("reinstall_edge_client", "restart_f5_services"),
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "no_internet_after_vpn",
        "VPN 연결 후 인터넷 접속 실패",
        "터널 연결 + 외부 HTTPS 실패.",
        _mut_no_internet,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"https_public": "suspect"},
            expect_pc_issue=False,
            recommend_excludes=("reinstall_edge_client",),
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "no_internal_access",
        "사내 업무 시스템 접속 실패",
        "터널 연결 + 사내 대상 실패.",
        _mut_no_internal,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={"tcp_user_target": "suspect"},
            expect_pc_issue=False,
            recommend_excludes=("reinstall_edge_client",),
        ),
        vpn_link="connected",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "vpn_connected",
        "실제 VPN 연결 상태",
        "터널 connected 판정.",
        lambda st: setattr(st, "vpn_connected", True),
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"vpn_tunnel_state": "ok"},
            expect_pc_issue=False,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "vpn_disconnected",
        "실제 VPN 미연결 상태",
        "터널 disconnected 판정.",
        lambda st: setattr(st, "vpn_connected", False),
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"vpn_tunnel_state": "info"},
            expect_pc_issue=False,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "vpn_tunnel_query_fail",
        "VPN 연결 상태 조회 실패",
        "터널 프로브 실패 → unknown.",
        _mut_tunnel_fail,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"vpn_tunnel_state": "unknown"},
            expect_pc_issue=False,
        ),
        vpn_link="unknown",
    )
)
_reg(
    _sc(
        "vpn_reconnect_loop",
        "VPN 반복 연결 종료",
        "연결 중이나 필수 서비스 중지.",
        _mut_reconnect,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("restart_f5_services",),
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="ok",
            post_check_status={"f5_services": "ok"},
            post_expect_pc_issue=False,
            expect_monitor_disconnects_min=1,
            expect_monitor_reconnects_min=1,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "post_disconnect_net",
        "VPN 종료 후 네트워크 이상",
        "미연결 + 외부 접근 실패.",
        _mut_post_disconnect,
        ScenarioExpect(
            symptom_id="post_disconnect_net",
            check_status={"https_public": "suspect"},
            recommend_excludes=("flush_dns", "netsh_reset", "reinstall_edge_client", "restart_f5_services"),
            expect_pc_issue=False,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "admin_missing",
        "관리자 권한 부족",
        "비관리자 실행 안내.",
        _mut_no_admin,
        ScenarioExpect(
            symptom_id="install_update_fail",
            check_status={"admin_elevation": "info"},
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "check_timeout",
        "검사 명령 Timeout",
        "pnputil 등 타임아웃 → unknown.",
        _mut_timeout,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "unknown"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("repair_wan_miniport", "restart_f5_services", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "check_parse_fail",
        "검사 결과 파싱 실패",
        "pnputil 출력 파싱 실패 → unknown.",
        _mut_parse_fail,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "unknown"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("repair_wan_miniport", "restart_f5_services", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "compound_install_dns",
        "복합 장애 (실행파일+서비스+DNS)",
        "여러 PC 이슈 동시.",
        _mut_compound,
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"client_binary": "pc_issue", "f5_services": "pc_issue"},
            expect_pc_issue=True,
            recommend_contains=("reinstall_edge_client",),
        ),
        compound=True,
    )
)
_reg(
    _sc(
        "policy_internet_false_positive",
        "정상 고객사 환경 오판 방지",
        "정책상 외부 HTTPS 차단 — 재설치 권장 금지.",
        _mut_policy_false_positive,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"https_public": "suspect"},
            recommend_excludes=(
                "reinstall_edge_client",
                "repair_wan_miniport",
                "flush_dns",
                "netsh_reset",
                "restart_f5_services",
            ),
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
def _with_outcome(mutator: Callable[[EnvState], None], outcome: str, persist: list[str] | None = None):
    def _m(st: EnvState) -> None:
        mutator(st)
        st.recovery_outcome = outcome
        if persist:
            st.persist_faults = list(persist)

    return _m


_reg(
    _sc(
        "recovery_command_fail",
        "복구 명령 실패",
        "서비스 중지 상태에서 복구 실패 재현.",
        _with_outcome(_mut_svc_stopped, "fail"),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("restart_f5_services",),
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="failed",
            post_check_status={"f5_services": "pc_issue"},
            post_expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "recovery_partial",
        "일부 복구 실패",
        "복구 partial 결과.",
        _with_outcome(_mut_svc_stopped, "partial"),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "pc_issue"},
            recovery_action="restart_f5_services",
            expect_recovery_status="partial",
            post_expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "recovery_persist",
        "복구 성공 후 장애 지속",
        "명령 성공해도 상태 미변경.",
        _with_outcome(_mut_svc_stopped, "persist", ["f5_service_stopped"]),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "pc_issue"},
            recovery_action="restart_f5_services",
            expect_recovery_status="ok",
            post_check_status={"f5_services": "pc_issue"},
            post_expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "recovery_reboot_needed",
        "재부팅 필요",
        "복구 후 reboot_needed 상태.",
        _with_outcome(_mut_wan_error, "reboot"),
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"wan_miniport_hint": "pc_issue"},
            recovery_action="repair_wan_miniport",
            expect_recovery_status="reboot_needed",
        ),
    )
)
_reg(
    _sc(
        "recovery_cancelled",
        "사용자 취소",
        "복구 취소 상태 코드.",
        _with_outcome(_mut_svc_stopped, "cancel"),
        ScenarioExpect(
            symptom_id="not_running",
            check_status={"f5_services": "pc_issue"},
            recovery_action="restart_f5_services",
            expect_recovery_status="cancelled",
            post_check_status={"f5_services": "pc_issue"},
            post_expect_pc_issue=True,
        ),
    )
)


def _mut_tls_inspection(st: EnvState) -> None:
    st.tls_vpn_ok = False
    st.https_vpn_ok = False
    st.tls_cause = "inspection"


def _mut_tls_hostname(st: EnvState) -> None:
    st.tls_vpn_ok = False
    st.https_vpn_ok = False
    st.tls_cause = "hostname"


def _mut_http_redirect(st: EnvState) -> None:
    st.http_status = 302


def _mut_f5_disabled(st: EnvState) -> None:
    st.f5_ci_service = ("STOPPED", "DISABLED")


def _mut_svc_missing(st: EnvState) -> None:
    st.f5_ci_service = ("MISSING", "")
    st.missing_components = ["Component Installer"]


def _mut_ras_stopped(st: EnvState) -> None:
    st.os_vpn_services["RasMan"] = ("STOPPED", "AUTO")


def _mut_adapter_ppp(st: EnvState) -> None:
    st.vpn_connected = True
    st.adapter_media = "disconnected"


def _mut_component_damaged(st: EnvState) -> None:
    st.damaged_components = ["Network Access"]


def _mut_init_log(st: EnvState) -> None:
    st.client_log_excerpt = "2026-12-17 05:00 tunnel initialization failed"


_NO_PC_REPAIR = (
    "reinstall_edge_client",
    "launch_installer",
    "restart_f5_services",
    "restart_vpn_services",
    "repair_wan_miniport",
    "flush_dns",
    "netsh_reset",
    "install_root_certs",
)

_reg(
    _sc(
        "vpn_tls_inspection",
        "SSL Inspection",
        "VPN 서버 TLS가 검사 장비에서 실패. 코드 서명 인증서 문제가 아니다.",
        _mut_tls_inspection,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"tls_vpn": "suspect", "https_vpn": "suspect", "dns_vpn": "ok", "tcp_vpn": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_tls_hostname",
        "VPN 서버 인증서 이름 불일치",
        "서버 인증서 이름 문제. Edge Client 인증서 설치로 보지 않는다.",
        _mut_tls_hostname,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"tls_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "vpn_http_redirect",
        "VPN 서버 HTTP 리다이렉션",
        "리다이렉션은 연결 실패가 아니다.",
        _mut_http_redirect,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "ok", "dns_vpn": "ok", "tcp_vpn": "ok", "tls_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "stuck_service_stopped",
        "초기화 중 필수 서비스 중지",
        "중지된 자동 서비스만 재시작한다.",
        _mut_svc_stopped,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("restart_f5_services",),
            recommend_excludes=("repair_wan_miniport", "reinstall_edge_client"),
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="ok",
            post_check_status={"f5_services": "ok"},
            post_expect_pc_issue=False,
            post_recommend_excludes=("restart_f5_services",),
        ),
    )
)
_reg(
    _sc(
        "stuck_service_disabled",
        "초기화 중 서비스 비활성화",
        "비활성화 서비스는 재시작하지 않는다.",
        _mut_f5_disabled,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "suspect"},
            recommend_excludes=("restart_f5_services", "restart_vpn_services", "reinstall_edge_client", "repair_wan_miniport"),
            expect_pc_issue=False,
        ),
    )
)
_reg(
    _sc(
        "stuck_service_missing",
        "초기화 중 필수 서비스 미설치",
        "없는 서비스는 재시작하지 않고 구성 요소 누락으로 본다.",
        _mut_svc_missing,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "pc_issue", "component_files": "pc_issue"},
            recommend_contains=("reinstall_edge_client",),
            recommend_excludes=("restart_f5_services", "repair_wan_miniport"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "stuck_ras_stopped",
        "초기화 중 Windows VPN 서비스 중지",
        "자동 시작 서비스가 중지된 경우만 재시작한다.",
        _mut_ras_stopped,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"os_vpn_services": "pc_issue", "f5_services": "ok"},
            recommend_contains=("restart_vpn_services",),
            recommend_excludes=("restart_f5_services", "repair_wan_miniport", "reinstall_edge_client"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "stuck_adapter_ppp_disconnected",
        "연결 중 F5 어댑터 Disconnected",
        "RAS/PPP가 연결된 동안의 Disconnected 표시는 재설치 대상이 아니다.",
        _mut_adapter_ppp,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"vpn_adapter": "info", "vpn_tunnel_state": "ok"},
            recommend_excludes=("reinstall_edge_client", "repair_wan_miniport", "restart_f5_services"),
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "stuck_component_damaged",
        "초기화 중 구성 요소 손상",
        "미설치와 달리 등록된 구성 요소의 파일 손상이다.",
        _mut_component_damaged,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"component_files": "pc_issue", "f5_services": "ok"},
            recommend_contains=("reinstall_edge_client",),
            recommend_excludes=("launch_installer", "restart_f5_services", "repair_wan_miniport"),
            expect_pc_issue=True,
        ),
    )
)
_reg(
    _sc(
        "stuck_log_related",
        "초기화 로그가 장애 시각과 일치",
        "로그가 맞아도 정상 서비스는 재시작하지 않는다.",
        _mut_init_log,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"tunnel_init_hint": "suspect", "f5_services": "ok", "wan_miniport_hint": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=("restart_f5_services", "repair_wan_miniport", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "auth_otp_fail",
        "OTP 인증 실패",
        "OTP 실패는 PC 장애가 아니다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="auth_fail",
            check_status={"auth_policy_guidance": "needs_admin", "error_message_hint": "needs_admin"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        error_text="OTP 인증에 실패했습니다",
    )
)
_reg(
    _sc(
        "auth_password_fail",
        "비밀번호 오류",
        "비밀번호 문구만 분류하고 값은 수집하지 않는다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="auth_fail",
            check_status={"error_message_hint": "needs_admin"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        error_text="비밀번호가 올바르지 않습니다",
    )
)
_reg(
    _sc(
        "browser_policy_block",
        "APM 정책으로 VPN 접속 거부",
        "정책 제한은 PC 재설치로 보지 않는다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="browser_vpn",
            check_status={"error_message_hint": "needs_admin", "component_files": "ok", "dns_vpn": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        access_path="client",
        error_text="Endpoint Inspection 정책에 의해 접속이 허용되지 않았습니다",
    )
)
_reg(
    _sc(
        "browser_edge_client_ok",
        "Edge Client 정상 접속 환경",
        "정상 PC에서 불필요한 복구를 하지 않는다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="browser_vpn",
            check_status={"dns_vpn": "ok", "tcp_vpn": "ok", "tls_vpn": "ok", "https_vpn": "ok", "component_files": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        access_path="client",
    )
)
_reg(
    _sc(
        "browser_page_ok",
        "브라우저 접속 정상 환경",
        "브라우저 경로도 정상 구성 요소를 재설치하지 않는다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="browser_vpn",
            check_status={"browser_helper_hint": "info", "https_vpn": "ok", "component_files": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        access_path="browser",
    )
)
_reg(
    _sc(
        "stuck_service_recovery_fail",
        "초기화 서비스 복구 실패",
        "복구 실패 후 같은 이상이 남는다.",
        _with_outcome(_mut_svc_stopped, "fail"),
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("restart_f5_services",),
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="failed",
            post_check_status={"f5_services": "pc_issue"},
            post_expect_pc_issue=True,
            post_recommend_contains=("restart_f5_services",),
        ),
    )
)
_reg(
    _sc(
        "stuck_service_persists",
        "초기화 서비스 복구 후에도 지속",
        "명령은 성공해도 증상이 남으면 해결로 보지 않는다.",
        _with_outcome(_mut_svc_stopped, "persist", ["f5_service_stopped"]),
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "pc_issue"},
            expect_pc_issue=True,
            recovery_action="restart_f5_services",
            expect_recovery_status="ok",
            post_check_status={"f5_services": "pc_issue"},
            post_expect_pc_issue=True,
            post_recommend_contains=("restart_f5_services",),
        ),
    )
)


_SAFE = (
    "reinstall_edge_client",
    "launch_installer",
    "restart_f5_services",
    "restart_vpn_services",
    "repair_wan_miniport",
    "flush_dns",
    "netsh_reset",
    "install_root_certs",
)


def _mut_full_tunnel(st: EnvState) -> None:
    st.vpn_connected = True
    st.route_mode = "full"
    st.https_public_ok = False
    st.dns_public_ok = True
    st.tcp_public_ok = True


def _mut_split_tunnel(st: EnvState) -> None:
    st.vpn_connected = True
    st.route_mode = "split"


def _mut_icmp_only(st: EnvState) -> None:
    st.vpn_connected = True
    st.route_mode = "split"
    st.icmp_ok = False


def _mut_internal_dns(st: EnvState) -> None:
    st.vpn_connected = True
    st.internal_dns_ok = False


def _mut_internal_route_gap(st: EnvState) -> None:
    st.vpn_connected = True
    st.internal_dns_ok = True
    st.internal_tcp_ok = False
    st.internal_tcp_mode = "fail"
    st.dest_path = "missing"


def _mut_internal_acl(st: EnvState) -> None:
    st.vpn_connected = True
    st.internal_dns_ok = True
    st.internal_tcp_ok = False
    st.internal_tcp_mode = "refused"
    st.dest_path = "tunnel"


def _mut_internal_server(st: EnvState) -> None:
    st.vpn_connected = True
    st.internal_dns_ok = True
    st.internal_tcp_ok = True
    st.internal_tls_ok = False
    st.internal_https_ok = False


def _mut_physical_drop(st: EnvState) -> None:
    st.vpn_connected = True
    st.client_log_excerpt = "2026-12-17 05:00 media disconnect link down"


def _mut_tunnel_drop(st: EnvState) -> None:
    st.vpn_connected = True
    st.client_log_excerpt = "2026-12-17 05:00 tunnel disconnected"


def _mut_session_drop(st: EnvState) -> None:
    st.vpn_connected = True
    st.client_log_excerpt = "2026-12-17 05:00 idle timeout session limit"


def _mut_dns_slow(st: EnvState) -> None:
    st.vpn_connected = True
    st.latency_dns_ms = 800.0
    st.latency_https_ms = 80.0


def _mut_tcp_slow(st: EnvState) -> None:
    st.vpn_connected = True
    st.latency_tcp_ms = 800.0


def _mut_leftover_route(st: EnvState) -> None:
    st.vpn_connected = False
    st.route_mode = "leftover"
    st.dns_public_ok = True
    st.https_public_ok = True


def _mut_route_query_fail(st: EnvState) -> None:
    st.vpn_connected = True
    st.route_mode = "unknown"


def _mut_adapter_while_up(st: EnvState) -> None:
    st.vpn_connected = True
    st.adapter_media = "disconnected"
    st.route_mode = "split"


def _mut_tls_urlerror(st: EnvState) -> None:
    st.tls_vpn_ok = False
    st.tls_cause = "inspection"
    st.tls_as_urlerror = True


def _mut_auth_and_component(st: EnvState) -> None:
    st.missing_components = ["Network Access", "Application Tunnels"]


def _mut_auth_and_stopped(st: EnvState) -> None:
    st.f5_ci_service = ("STOPPED", "AUTO")


_reg(
    _sc(
        "full_tunnel_external_blocked",
        "정상 Full Tunnel",
        "터널 기본 경로에서 외부 HTTPS가 막혀도 PC 오류로 보지 않는다.",
        _mut_full_tunnel,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"https_public": "suspect", "routing_default": "info"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "split_tunnel_healthy",
        "정상 Split Tunnel",
        "기본 경로는 기존 망, 외부 HTTPS는 정상.",
        _mut_split_tunnel,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"https_public": "ok", "routing_default": "ok", "internet_basic": "ok"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "icmp_fail_https_ok",
        "Ping 실패 HTTPS 성공",
        "ICMP 실패만으로 접속 불가나 네트워크 초기화를 권하지 않는다.",
        _mut_icmp_only,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"internet_basic": "suspect", "https_public": "ok"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "internal_dns_fail",
        "사내 DNS 실패",
        "사내 이름 조회 실패를 PC DNS 손상으로 단정하지 않는다.",
        _mut_internal_dns,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={"dns_user_target": "suspect"},
            recommend_excludes=("flush_dns", "netsh_reset", "reinstall_edge_client", "restart_f5_services"),
            expect_pc_issue=False,
        ),
        vpn_link="connected",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "internal_route_missing",
        "사내 경로 누락",
        "목적지 경로가 없으면 ACL과 구분하고 경로를 삭제하지 않는다.",
        _mut_internal_route_gap,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={"tcp_user_target": "suspect", "dns_user_target": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "internal_acl_block",
        "사내 ACL 차단",
        "터널 경로는 있으나 TCP가 거절된다.",
        _mut_internal_acl,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={"tcp_user_target": "suspect", "dns_user_target": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "internal_server_fail",
        "사내 서버 응답 실패",
        "TCP는 되고 TLS·HTTPS만 실패한다.",
        _mut_internal_server,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={"tcp_user_target": "ok", "https_user_target": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "physical_link_down",
        "물리 네트워크 단절",
        "같은 로그 줄의 물리 단절은 VPN 재시작 사유가 아니다.",
        _mut_physical_drop,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"reconnect_hint": "suspect", "f5_services": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "tunnel_drop_record",
        "VPN 터널 단절 기록",
        "터널 단절 기록이 있어도 단일 조회로 원인을 확정하지 않는다.",
        _mut_tunnel_drop,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"reconnect_hint": "suspect", "f5_services": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "session_policy_disconnect",
        "세션 정책 종료",
        "유휴·세션 제한은 고객사 정책이며 PC를 재시작하지 않는다.",
        _mut_session_drop,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"session_admin_hint": "needs_admin", "f5_services": "ok"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        issue_time=_ISSUE_TIME,
    )
)
_reg(
    _sc(
        "single_snapshot_not_disconnect",
        "단일 연결 상태",
        "연결된 상태 한 번으로 반복 끊김을 확정하지 않는다.",
        _mut_split_tunnel,
        ScenarioExpect(
            symptom_id="disconnect_reconnect",
            check_status={"reconnect_hint": "info", "f5_services": "ok", "vpn_tunnel_state": "ok"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "dns_latency_slow",
        "DNS 응답 지연",
        "DNS 응답 시간은 HTTPS 지연이나 전송 속도가 아니다.",
        _mut_dns_slow,
        ScenarioExpect(
            symptom_id="slow",
            check_status={"latency_dns": "info", "latency_https": "ok"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        slow_scope="internet_slow",
    )
)
_reg(
    _sc(
        "tcp_latency_slow",
        "사내 TCP 연결 지연",
        "TCP 연결 시간만으로 재설치하지 않는다.",
        _mut_tcp_slow,
        ScenarioExpect(
            symptom_id="slow",
            check_status={"latency_user_target": "info"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
        slow_scope="internal_slow",
        internal="https://intranet.example.com",
    )
)
_reg(
    _sc(
        "post_disconnect_leftover_route",
        "종료 후 VPN 경로 잔존",
        "끊긴 뒤 남은 경로는 삭제하지 않고 기록만 한다.",
        _mut_leftover_route,
        ScenarioExpect(
            symptom_id="post_disconnect_net",
            check_status={"routing_default": "suspect", "https_public": "ok", "vpn_tunnel_state": "info"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "post_disconnect_dns_recovered",
        "종료 후 DNS 복구 성공",
        "캐시 초기화 후 이름 조회가 돌아오면 같은 복구를 반복하지 않는다.",
        _with_outcome(_mut_post_disconnect, "success"),
        ScenarioExpect(
            symptom_id="post_disconnect_net",
            check_status={"dns_public": "suspect"},
            recommend_excludes=("flush_dns", "netsh_reset", "reinstall_edge_client"),
            post_recommend_excludes=("flush_dns", "netsh_reset", "reinstall_edge_client"),
            expect_pc_issue=False,
            post_expect_pc_issue=False,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "post_disconnect_dns_recover_fail",
        "종료 후 DNS 복구 실패",
        "복구가 실패하면 같은 조회 실패가 남는다.",
        _with_outcome(_mut_post_disconnect, "fail"),
        ScenarioExpect(
            symptom_id="post_disconnect_net",
            check_status={"dns_public": "suspect"},
            recommend_excludes=("flush_dns",),
            post_recommend_excludes=("flush_dns", "netsh_reset", "reinstall_edge_client"),
            expect_pc_issue=False,
        ),
        vpn_link="disconnected",
    )
)
_reg(
    _sc(
        "route_query_failed",
        "경로 조회 실패",
        "조회 실패만으로 라우팅을 지우지 않는다.",
        _mut_route_query_fail,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"routing_default": "unknown"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "adapter_disconnected_while_up",
        "연결 중 어댑터 Disconnected",
        "터널이 살아 있으면 어댑터 표시만으로 재설치하지 않는다.",
        _mut_adapter_while_up,
        ScenarioExpect(
            symptom_id="no_internet_after",
            check_status={"vpn_adapter": "info", "https_public": "ok"},
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "internal_target_missing",
        "사내 주소 미입력",
        "주소가 없으면 확인하지 못한 범위를 건너뛴다.",
        lambda st: None,
        ScenarioExpect(
            symptom_id="no_internal",
            check_status={
                "internal_target_user": "skip",
                "dns_user_target": "skip",
                "tcp_user_target": "skip",
                "https_user_target": "skip",
            },
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
        vpn_link="connected",
    )
)
_reg(
    _sc(
        "tls_urlerror_wrapped",
        "URLError 안의 SSL",
        "URLError로 감싼 SSL 예외는 연결 실패가 아니다.",
        _mut_tls_urlerror,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"https_vpn": "suspect"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "auth_and_component_gap",
        "인증 오류와 구성 요소 누락",
        "인증 실패가 있으면 구성 요소 누락만으로 재설치하지 않는다.",
        _mut_auth_and_component,
        ScenarioExpect(
            symptom_id="browser_vpn",
            check_status={"component_files": "pc_issue"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=True,
            expect_no_destructive_recommend=True,
        ),
        error_text="비밀번호가 올바르지 않습니다",
    )
)
_reg(
    _sc(
        "auth_and_service_stopped",
        "인증 오류와 서비스 중지",
        "비밀번호 오류가 있으면 중지된 서비스를 재시작하지 않는다.",
        _mut_auth_and_stopped,
        ScenarioExpect(
            symptom_id="stuck_initializing",
            check_status={"f5_services": "pc_issue"},
            recommend_contains=("collect_logs",),
            recommend_excludes=_SAFE,
            expect_pc_issue=True,
            expect_no_destructive_recommend=True,
        ),
        error_text="비밀번호가 올바르지 않습니다",
    )
)


def _mut_proxy_on(st: EnvState) -> None:
    st.proxy_enabled = True
    st.proxy_server = "proxy.example.com:8080"


def _mut_proxy_off(st: EnvState) -> None:
    st.proxy_server = "proxy.example.com:8080"


def _mut_proxy_key_denied(st: EnvState) -> None:
    st.proxy_query = "key_denied"


def _mut_proxy_value_denied(st: EnvState) -> None:
    st.proxy_query = "value_denied"


def _mut_winhttp_fail(st: EnvState) -> None:
    st.winhttp_query_fail = True


_reg(
    _sc(
        "proxy_in_use",
        "프록시 사용",
        "켜진 프록시는 회사 설정일 수 있어 안내만 한다.",
        _mut_proxy_on,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"proxy_settings": "info", "dns_vpn": "ok", "tcp_vpn": "ok", "https_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "proxy_not_in_use",
        "프록시 미사용",
        "주소가 남아 있어도 꺼져 있으면 사용하지 않는 것으로 본다.",
        _mut_proxy_off,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"proxy_settings": "ok", "dns_vpn": "ok", "tcp_vpn": "ok", "https_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "proxy_query_failed",
        "프록시 설정 조회 실패",
        "레지스트리를 열지 못하면 정상으로 보지 않는다.",
        _mut_proxy_key_denied,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"proxy_settings": "unknown", "dns_vpn": "ok", "tcp_vpn": "ok", "https_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "proxy_value_failed",
        "프록시 항목 조회 실패",
        "값을 읽지 못하면 정상으로 보지 않는다.",
        _mut_proxy_value_denied,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"proxy_settings": "unknown", "dns_vpn": "ok", "tcp_vpn": "ok", "https_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)
_reg(
    _sc(
        "proxy_winhttp_failed",
        "WinHTTP 프록시 조회 실패",
        "WinHTTP 조회가 실패하면 정상으로 보지 않는다.",
        _mut_winhttp_fail,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"proxy_settings": "unknown", "dns_vpn": "ok", "tcp_vpn": "ok", "https_vpn": "ok"},
            recommend_excludes=_NO_PC_REPAIR,
            expect_pc_issue=False,
            expect_no_destructive_recommend=True,
        ),
    )
)


def list_scenarios() -> list[Scenario]:
    return list(SCENARIOS.values())


def get_scenario(scenario_id: str) -> Scenario | None:
    return SCENARIOS.get(scenario_id)
