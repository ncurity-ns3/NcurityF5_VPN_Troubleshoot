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
        "vpn_dns_fail",
        "VPN 서버 DNS 조회 실패",
        "getaddrinfo 실패.",
        _mut_dns_fail,
        ScenarioExpect(
            symptom_id="login_page_fail",
            check_status={"dns_vpn": "suspect"},
            recommend_contains=("flush_dns",),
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
            # diagnose.check_https_vpn treats HTTPError as Exception → suspect
            check_status={"https_vpn": "suspect", "dns_vpn": "ok", "tcp_vpn": "ok"},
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
            check_status={"latency_https": "info"},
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
            recommend_contains=("flush_dns",),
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
            recommend_excludes=("reinstall_edge_client", "repair_wan_miniport"),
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


def list_scenarios() -> list[Scenario]:
    return list(SCENARIOS.values())


def get_scenario(scenario_id: str) -> Scenario | None:
    return SCENARIOS.get(scenario_id)
