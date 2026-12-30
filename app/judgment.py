"""Separate observation, cause, and recovery advice.

Check status (ok / pc_issue / suspect / …) stays an observation.
Cause certainty and which recovery to offer are decided here, together with
the selected symptom. A single status value does not do both jobs.

Technical decisions use CheckResult.facts. User-facing wording is not matched.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.diagnose import CheckResult, DiagnosisReport
from app.user_symptoms import RECOVERY_ACTIONS, RecoveryActionSpec, get_symptom

# Actions that change customer policy or Windows system configuration.
# Never offered from an observation alone.
_POLICY_ACTIONS = frozenset({"netsh_reset", "run_sfc", "run_dism_restore"})

_SERVICE_RESTARTS = frozenset({"restart_f5_services", "restart_vpn_services"})

# A later action is withheld only when an earlier one can change whether it is still appropriate.
# Service restart and DNS flush stay independent of install/reinstall.
_WAIT_FOR: dict[str, tuple[str, ...]] = {
    "launch_installer": ("install_root_certs",),
    "reinstall_edge_client": ("install_root_certs",),
}

# Follow-ups a reboot can change. Independent actions (flush_dns) stay available.
_REBOOT_AFFECTS: dict[str, frozenset[str]] = {
    "netsh_reset": frozenset(
        {
            "launch_installer",
            "reinstall_edge_client",
            "repair_wan_miniport",
            "restart_f5_services",
            "restart_vpn_services",
            "restart_f5_processes",
            "install_root_certs",
        }
    ),
    "repair_wan_miniport": frozenset(
        {"reinstall_edge_client", "launch_installer", "restart_vpn_services"}
    ),
    "reinstall_edge_client": frozenset(
        {
            "launch_installer",
            "repair_wan_miniport",
            "restart_f5_services",
            "restart_vpn_services",
        }
    ),
    "launch_installer": frozenset(
        {"reinstall_edge_client", "repair_wan_miniport", "restart_f5_services"}
    ),
    "run_sfc": frozenset(
        {
            "reinstall_edge_client",
            "launch_installer",
            "restart_f5_services",
            "restart_vpn_services",
        }
    ),
    "run_dism_restore": frozenset({"reinstall_edge_client", "launch_installer"}),
}

_PRIORITY = {
    "install_root_certs": 10,
    "restart_f5_services": 20,
    "restart_vpn_services": 30,
    "restart_f5_processes": 40,
    "flush_dns": 50,
    "repair_wan_miniport": 60,
    "launch_installer": 70,
    "collect_logs": 65,
    "reinstall_edge_client": 80,
}

_GUIDANCE_ONLY = frozenset(
    {
        "update_fail_hint",
        "tunnel_init_hint",
        "bigip_possible_hint",
        "reconnect_hint",
        "post_disconnect_net_hint",
        "session_admin_hint",
        "policy_internet_note",
        "slow_scope_note",
        "auth_failure_hint",
        "tunnel_policy_hint",
    }
)

_ACTION_CHECKS = {
    "launch_installer": ("install_presence", "component_files"),
    "reinstall_edge_client": ("install_presence", "component_files", "client_binary", "vpn_adapter"),
    "restart_f5_services": ("f5_services",),
    "restart_vpn_services": ("os_vpn_services",),
    "restart_f5_processes": ("process_runtime",),
    "repair_wan_miniport": ("wan_miniport_hint",),
    "install_root_certs": ("cert_sectigo_chain",),
    "flush_dns": ("dns_vpn", "dns_public", "dns_user_target", "latency_dns"),
}

_DESTINATION_SKIPS = frozenset(
    {
        "internal_target_user",
        "internal_target_config",
        "dns_user_target",
        "tcp_user_target",
        "https_user_target",
        "latency_user_target",
        "dns_internal",
        "https_internal",
    }
)

_GAP_FACTS = (
    ("component_gap", "missing"),
    ("component_gap", "damaged"),
    ("binary_gap", "missing"),
    ("adapter_state", "missing"),
)


@dataclass
class Finding:
    """One check, read as observation plus a separate cause judgment."""

    check_id: str
    label: str
    observation: str
    detail: str
    relevance: str  # direct | supporting | none
    cause: str  # confirmed | candidate | observation_only | not_cause
    confidence: str  # high | medium | low | none
    recoverable: str  # direct | conditional | none
    needs_input: bool = False
    query_failed: bool = False
    skip_class: str = ""  # input_missing | predecessor | environment | optional | unspecified
    evidence: str = ""


@dataclass
class Advice:
    action_id: str
    spec: RecoveryActionSpec
    reason: str
    basis: str  # confirmed | conditional
    priority: int = 100


@dataclass
class CaseJudgment:
    findings: list[Finding] = field(default_factory=list)
    advice: list[Advice] = field(default_factory=list)
    suppressed: list[tuple[str, str]] = field(default_factory=list)
    needs_input: bool = False
    query_failed: bool = False
    incomplete: bool = False
    needs_admin: bool = False
    has_relevant_abnormal: bool = False
    cause_confirmed: bool = False
    product_absent: bool = False
    product_partial: bool = False
    install_state: str = "unchecked"  # unchecked | unknown | absent | installed | partial
    installer_checked: str = "not_checked"  # not_checked | available | unknown | disabled
    install_block: str = ""
    user_summary: str = ""

    @property
    def advice_pairs(self) -> list[tuple[RecoveryActionSpec, str]]:
        return [(a.spec, a.reason) for a in self.advice]


def judge(report: DiagnosisReport, blocked_actions: set[str] | frozenset[str] | None = None) -> CaseJudgment:
    blocked = set(blocked_actions or ())
    findings = [_assess(report.symptom_id, r) for r in report.results]
    install_state = _install_state(report.results)
    installer_checked = _installer_checked(report.results)
    case = CaseJudgment(
        findings=findings,
        needs_input=any(f.skip_class == "input_missing" for f in findings),
        query_failed=any(f.query_failed for f in findings),
        incomplete=any(
            f.skip_class in ("predecessor", "environment", "unspecified")
            or (f.skip_class == "optional" and f.check_id in _DESTINATION_SKIPS)
            for f in findings
        ),
        needs_admin=any(f.observation == "needs_admin" for f in findings),
        has_relevant_abnormal=any(
            f.relevance == "direct" and f.observation in ("pc_issue", "suspect") for f in findings
        ),
        cause_confirmed=any(f.cause == "confirmed" for f in findings),
        product_absent=install_state == "absent",
        product_partial=install_state == "partial",
        install_state=install_state,
        installer_checked=installer_checked,
        install_block=_install_block(report.results),
    )
    if report.cancelled:
        case.advice = []
        case.suppressed = [("recovery", "중지된 진단에서는 복구를 권하지 않습니다")]
    elif _post_disconnect_gate(report):
        case.advice = []
        case.suppressed = [
            ("recovery", "VPN 종료 후 상태라는 전제 조건을 확인하지 못해 복구를 권하지 않습니다")
        ]
    else:
        case.advice, case.suppressed = _plan(report, findings, case, blocked)
        if any(str(item.facts.get("state_changed") or "") == "yes" for item in report.results):
            for item in list(case.advice):
                if item.action_id != "collect_logs":
                    case.suppressed.append(
                        (item.action_id, "점검 도중 VPN 연결 상태가 바뀌어 복구를 권하지 않습니다")
                    )
            case.advice = [item for item in case.advice if item.action_id == "collect_logs"]
    case.user_summary = _summary(report, case)
    return case


def compare_reports(before: DiagnosisReport, after: DiagnosisReport) -> list[dict[str, str]]:
    """Before/after observation status for checks present in either report.

    unknown → info/ok is not treated as resolved. Only a prior abnormal
    observation (pc_issue or suspect) that is now ok counts as resolved.
    """
    prev = {r.id: r for r in before.results}
    nxt = {r.id: r for r in after.results}
    rows: list[dict[str, str]] = []
    for cid in list(dict.fromkeys([*prev.keys(), *nxt.keys()])):
        b = prev.get(cid)
        a = nxt.get(cid)
        bs = b.status if b else ""
        as_ = a.status if a else ""
        if bs == as_:
            change = "unchanged"
        elif as_ == "ok" and bs in ("pc_issue", "suspect"):
            change = "resolved"
        elif bs == "unknown" and as_ in ("ok", "info"):
            change = "inconclusive"
        elif bs == "skip" and as_ in ("ok", "info"):
            change = "now_checked"
        elif bs in ("ok", "info") and as_ in ("pc_issue", "suspect", "unknown"):
            change = "worsened"
        elif not bs:
            change = "new"
        else:
            change = "changed"
        label = (a or b).user_label if (a or b) else cid
        rows.append(
            {
                "id": cid,
                "label": label,
                "before": bs or "(없음)",
                "after": as_ or "(없음)",
                "change": change,
            }
        )
    return rows


def reboot_blocked_actions(action_id: str) -> set[str]:
    """Actions blocked until reboot, including the action that required it.

    Independent work such as DNS flush is not included.
    """
    affected = set(_REBOOT_AFFECTS.get(action_id, ()))
    spec = RECOVERY_ACTIONS.get(action_id)
    if action_id in _REBOOT_AFFECTS or (spec is not None and spec.needs_reboot):
        affected.add(action_id)
    return affected


POST_DISCONNECT_STATE_BLOCK = (
    "현재 VPN 연결이 종료된 상태인지 확인되지 않아 이 작업을 진행할 수 없어요. "
    "VPN 연결 상태를 확인한 뒤 다시 점검해 주세요."
)


def post_disconnect_live_state_allowed(report: DiagnosisReport | None, action_id: str) -> tuple[bool, str]:
    """Check the live VPN state for post-disconnect recovery.

    This queries Windows, so callers must run it off the UI thread:
    during asynchronous recovery preparation and again immediately before
    the recovery action changes the system.
    """
    if report is None or report.symptom_id != "post_disconnect_net":
        return True, ""
    if action_id == "collect_logs":
        return True, ""
    if _post_disconnect_gate(report):
        return False, "VPN 종료 후 상태라는 전제 조건을 확인하지 못해 이 작업을 진행할 수 없어요."
    try:
        from app.vpn_monitor import probe_vpn_tunnel_state

        current, _evidence = probe_vpn_tunnel_state()
    except Exception:  # noqa: BLE001
        current = "unknown"
    if current != "disconnected":
        return False, POST_DISCONNECT_STATE_BLOCK
    return True, ""


def execution_allowed(
    report: DiagnosisReport | None,
    action_id: str,
    *,
    blocked: set[str] | frozenset[str] | None = None,
    reboot_hold: set[str] | frozenset[str] | None = None,
    stale: bool = False,
) -> tuple[bool, str]:
    """Whether this action is still an allowed recommendation on the current report.

    Uses only the stored diagnosis result. Live VPN detection is not performed here,
    because this function is called on the UI thread.
    """
    if report is None:
        return False, "현재 점검 결과가 없어요. 먼저 점검을 진행해 주세요."
    if stale:
        return False, "점검 정보가 바뀌었어요. 다시 점검한 뒤 복구를 진행해 주세요."
    if report.cancelled:
        return False, "점검이 중지된 결과예요. 다시 점검한 뒤 복구를 진행해 주세요."
    held = set(reboot_hold or ())
    if action_id in held:
        return False, "PC를 다시 시작한 뒤에 이 작업을 진행할 수 있어요."
    if report.symptom_id == "post_disconnect_net":
        if _post_disconnect_gate(report) and action_id != "collect_logs":
            return False, "VPN 종료 후 상태라는 전제 조건을 확인하지 못해 이 작업을 진행할 수 없어요."
    case = judge(report, blocked_actions=set(blocked or ()) | held)
    if not any(item.action_id == action_id for item in case.advice):
        return False, "이번 점검 결과에서는 이 작업을 진행할 수 없어요."
    return True, ""


def action_targets_still_open(before: DiagnosisReport, after: DiagnosisReport, action_id: str) -> bool:
    """True when a check this action was meant to change is still abnormal."""
    targets = _ACTION_CHECKS.get(action_id, ())
    if not targets:
        return False
    prev = {r.id: r.status for r in before.results}
    nxt = {r.id: r.status for r in after.results}
    bad = {"pc_issue", "suspect", "unknown"}
    saw = False
    for cid in targets:
        if cid not in prev and cid not in nxt:
            continue
        saw = True
        if nxt.get(cid, prev.get(cid)) in bad:
            return True
    return saw and False


def _fact(result: CheckResult, key: str) -> str:
    return (result.facts or {}).get(key, "")


def _install_state(results: list[CheckResult]) -> str:
    presence = next((r for r in results if r.id == "install_presence"), None)
    if presence is None:
        return "unchecked"
    state = _fact(presence, "install_state")
    if state in ("absent", "installed", "partial", "unknown"):
        return state
    return "unknown"


def _installer_checked(results: list[CheckResult]) -> str:
    row = next((r for r in results if r.id == "windows_installer"), None)
    if row is None:
        return "not_checked"
    state = _fact(row, "installer_service")
    if state == "available":
        return "available"
    if state == "disabled":
        return "disabled"
    return "unknown"


def _install_block(results: list[CheckResult]) -> str:
    """A confirmed condition that must be cleared before install or reinstall."""
    for result in results:
        if _fact(result, "trust_blocks_followup") == "yes" or (
            _fact(result, "cert_defect") in ("signing_error", "trust_remains")
            and _fact(result, "evidence_target")
        ):
            return "같은 설치 파일의 서명 신뢰 오류가 남아 있어 설치나 재설치를 권하지 않습니다."
        if _fact(result, "installer_busy") == "yes":
            return "다른 설치 작업이 진행 중입니다. 끝난 뒤 다시 진단해 주세요."
        if _fact(result, "installer_service") == "disabled":
            return "Windows Installer가 사용 안 함입니다. 시작 유형은 바꾸지 않습니다."
        if _fact(result, "reboot_block") == "f5":
            return "F5 관련 재부팅 대기가 있습니다. 다시 시작한 뒤 진단을 반복해 주세요."
        if _fact(result, "storage_block") in ("temp", "disk"):
            return "설치에 필요한 디스크 또는 TEMP 접근이 되지 않습니다."
        if _fact(result, "installer_file") == "unapproved":
            return "선택한 파일이 승인된 VPN 설치 파일로 확인되지 않아 설치를 권하지 않습니다."
        if _fact(result, "installer_file") in ("corrupt", "denied", "trust"):
            return "설치 파일에 접근할 수 없거나 서명 문제가 확인되어 설치를 권하지 않습니다."
        if _fact(result, "security_block") == "yes":
            return "장애 대상 파일이 보안 정책에 차단되어 설치와 재설치를 보류합니다."
    return ""


def _has_concrete_gap(result: CheckResult) -> bool:
    return any(_fact(result, key) == value for key, value in _GAP_FACTS)


def _restart_ready(result: CheckResult) -> bool:
    return (
        _fact(result, "service_presence") == "installed"
        and _fact(result, "start_type") == "auto"
        and _fact(result, "runtime") == "stopped"
    )


def _signing_evidence(result: CheckResult) -> bool:
    return _fact(result, "cert_defect") == "signing_error" and bool(_fact(result, "evidence_target"))


def _skip_class(result: CheckResult) -> str:
    if result.status != "skip":
        return ""
    kind = _fact(result, "skip_reason")
    if kind in ("input_missing", "predecessor", "environment", "optional"):
        return kind
    return "unspecified"


def _assess(symptom_id: str, result: CheckResult) -> Finding:
    status = result.status
    guidance = result.id in _GUIDANCE_ONLY
    # A time-matched initialization failure is an observed failure record.
    # It remains visible even though it does not by itself authorize recovery.
    if result.id == "tunnel_init_hint" and status in ("suspect", "pc_issue"):
        guidance = False
    sym = get_symptom(symptom_id)
    in_symptom = bool(sym and result.id in sym.check_ids)
    skip_class = _skip_class(result)
    if guidance or status in ("ok", "info"):
        relevance = "supporting" if in_symptom else "none"
    elif in_symptom and status in ("pc_issue", "suspect", "unknown", "skip", "needs_admin"):
        relevance = "direct"
    else:
        relevance = "none"

    needs_input = skip_class == "input_missing"
    query_failed = status == "unknown"
    disabled = _fact(result, "start_type") == "disabled"
    signing = result.id == "cert_sectigo_chain" and status == "pc_issue" and _signing_evidence(result)

    cause = "not_cause"
    confidence = "none"
    recoverable = "none"
    if guidance or status in ("ok", "info"):
        cause = "not_cause"
    elif needs_input or skip_class:
        cause = "not_cause"
    elif query_failed or status == "needs_admin":
        cause = "not_cause"
    elif signing:
        cause = "confirmed"
        confidence = "high"
        recoverable = "direct"
    elif result.id == "install_presence" and status == "pc_issue" and _fact(result, "install_state") == "absent":
        cause = "observation_only"
        confidence = "low"
        recoverable = "conditional"
    elif disabled:
        cause = "observation_only"
        confidence = "medium"
        recoverable = "none"
    elif status == "pc_issue":
        cause = "candidate"
        confidence = "medium"
        recoverable = "direct"
    elif status == "suspect":
        cause = "candidate"
        confidence = "low"
        recoverable = "conditional"

    return Finding(
        check_id=result.id,
        label=result.user_label,
        observation=status,
        detail=result.user_detail,
        relevance=relevance,
        cause=cause,
        confidence=confidence,
        recoverable=recoverable,
        needs_input=needs_input,
        query_failed=query_failed,
        skip_class=skip_class,
        evidence=result.tech_detail or result.user_detail,
    )


def _mapped_actions(symptom_id: str, result: CheckResult) -> list[str]:
    sym = get_symptom(symptom_id)
    if sym and result.id in sym.recommended_map:
        return list(sym.recommended_map[result.id])
    if result.fix_action:
        return [result.fix_action]
    return []


def _reject(
    aid: str,
    result: CheckResult,
    finding: Finding,
    case: CaseJudgment,
    blocked: set[str],
) -> tuple[str, str]:
    """Return (code, message). Empty code means the action may be advised."""
    spec = RECOVERY_ACTIONS.get(aid)
    if spec is None:
        return "unknown", "알 수 없는 복구 작업"
    if aid in _POLICY_ACTIONS:
        return "policy", "고객사 정책이나 Windows 시스템 설정을 근거 없이 바꾸지 않습니다"
    if aid in blocked:
        return "repeat", "같은 작업을 이미 실행했습니다. 상태가 끝나기 전에 반복하지 않습니다"
    if finding.needs_input or finding.skip_class:
        return "skip", "검사를 실행하지 않은 항목만으로 복구를 권하지 않습니다"
    if finding.query_failed:
        return "query", "조회 실패만으로 복구를 권하지 않습니다"
    if result.status in ("ok", "info", "skip", "unknown", "needs_admin"):
        return "status", "이 검사 결과만으로 복구를 권하지 않습니다"
    if aid in _SERVICE_RESTARTS:
        if _fact(result, "service_presence") == "missing":
            return "service-missing", "설치되지 않은 서비스는 재시작으로 복구하지 않습니다"
        if _fact(result, "start_type") == "disabled":
            return "service-disabled", "비활성화된 서비스는 시작 유형을 바꾸지 않으면 시작할 수 없습니다"
        if not _restart_ready(result):
            return "service-state", "중지 상태만으로 재시작이 필요한 서비스로 보지 않습니다"
    if _fact(result, "cert_scope") == "server_tls" and aid in (
        "install_root_certs",
        "reinstall_edge_client",
        "launch_installer",
        "netsh_reset",
    ):
        return "server-tls", "VPN 서버 TLS 문제는 Edge Client 코드 서명 인증서 설치나 재설치로 해결하지 않습니다"
    if _fact(result, "https_stage") in ("http_status", "redirect") and aid in (
        "flush_dns",
        "netsh_reset",
        "reinstall_edge_client",
        "launch_installer",
        "install_root_certs",
    ):
        return "http-reached", "HTTP 응답이나 리다이렉션은 네트워크 연결 실패가 아닙니다"
    if aid == "netsh_reset" and _fact(result, "dns_cause") == "lookup_failed":
        return "dns-unconfirmed", "이름 조회 실패만으로 PC DNS를 초기화하지 않습니다"
    if (
        aid == "flush_dns"
        and _fact(result, "dns_cause") == "lookup_failed"
        and _fact(result, "cache_corrupt") != "yes"
    ):
        return "dns-cache-unconfirmed", "이름 조회 실패만으로 DNS 캐시 이상을 확인할 수 없어 캐시 초기화를 권하지 않습니다"
    if aid == "repair_wan_miniport" and _fact(result, "miniport_fault") not in ("missing", "error"):
        return "miniport-healthy", "누락이나 실제 오류가 없는 WAN Miniport는 삭제하거나 다시 시작하지 않습니다"
    if _fact(result, "auth_cause") and aid in (
        "reinstall_edge_client",
        "launch_installer",
        "restart_f5_services",
        "restart_vpn_services",
        "restart_f5_processes",
        "repair_wan_miniport",
        "flush_dns",
        "netsh_reset",
        "install_root_certs",
    ):
        return "auth-not-pc", "계정·OTP·SAML·정책 문제는 PC 복구로 해결하지 않습니다"
    if aid == "reinstall_edge_client" and _fact(result, "link_display") == "disconnected_while_tunnel":
        return "ras-adapter", "RAS/PPP가 연결된 동안 어댑터가 Disconnected로 보여도 재설치하지 않습니다"
    if aid == "install_root_certs" and _fact(result, "cert_defect") == "trust_remains":
        return "cert-remains", "인증서는 이미 있으나 같은 설치 파일의 신뢰 오류가 남아 다시 설치하지 않습니다"
    if aid == "install_root_certs" and not _signing_evidence(result):
        return "cert-evidence", "서명 오류가 장애가 난 설치 파일과 일치할 때만 인증서 설치를 권합니다"
    if aid in ("launch_installer", "reinstall_edge_client") and case.install_block:
        return "install-block", case.install_block
    if aid == "reinstall_edge_client":
        if case.install_state in ("unchecked", "unknown"):
            return "install-unknown", "설치 여부를 확인하지 못한 상태에서는 삭제 후 재설치를 권하지 않습니다"
        if case.install_state == "absent":
            return "install-shape", "설치되어 있지 않은 상태에서는 삭제 후 재설치를 권하지 않습니다"
        if not _has_concrete_gap(result):
            return "no-gap", "부분 설치나 설치 여부만으로 삭제 후 재설치를 결정하지 않습니다"
    if aid == "launch_installer":
        if case.install_state != "absent":
            return "install-shape", "설치 여부가 미설치로 확인된 경우에만 설치 파일 실행을 권합니다"
        if case.installer_checked == "unknown":
            return "installer-unknown", "Windows Installer 상태를 확인하지 못해 설치 실행을 권하지 않습니다"
        if case.installer_checked == "disabled":
            return "installer-disabled", "Windows Installer가 사용 안 함입니다. 시작 유형은 바꾸지 않습니다."
    if spec.destructive and result.status != "pc_issue":
        return "risk", "위험 작업은 그 작업이 다루는 상태가 확인된 뒤에만 권합니다"
    if spec.requires_confirm and not spec.destructive and result.status != "pc_issue":
        return "confirm", "확인이 필요한 작업은 해당 상태가 확인된 뒤에만 권합니다"
    if result.status == "suspect" and (spec.destructive or spec.requires_confirm):
        return "suspect", "원인 후보만으로 위험하거나 확인이 필요한 작업을 권하지 않습니다"
    if finding.relevance != "direct":
        return "relevance", "선택한 증상과 직접 관련되지 않습니다"
    return "", ""


def _reason(aid: str, result: CheckResult, finding: Finding, case: CaseJudgment) -> tuple[str, str]:
    if finding.cause == "confirmed":
        target = _fact(result, "evidence_target")
        basis = "confirmed"
        why = f"설치 파일 {target}의 서명 오류와 인증서 상태가 함께 확인되었어요."
    elif aid == "launch_installer":
        basis = "conditional"
        why = "VPN 프로그램이 설치되어 있지 않아요. 회사에서 받은 설치 파일로 설치할 수 있어요."
        if case.installer_checked == "not_checked":
            why += " Windows 설치 기능, 재부팅 대기, 보안 설정은 이번에 확인하지 않았어요."
        elif case.installer_checked == "available":
            why += " Windows 설치 기능은 사용할 수 있는 상태예요."
    elif aid == "flush_dns":
        basis = "conditional"
        why = (
            "사이트 주소를 찾지 못했어요. 이름 조회 실패만으로 이름 조회 설정에 문제가 있다고 볼 수는 없어요. "
            "주소 조회에 사용하는 임시 저장 정보를 정리해 볼 수 있어요."
        )
    elif aid == "repair_wan_miniport":
        basis = "conditional"
        why = "VPN 연결에 필요한 Windows 장치에 문제가 확인되었어요. 이 장치를 복구해 볼 수 있어요."
    elif aid == "reinstall_edge_client":
        basis = "conditional"
        why = "VPN 프로그램은 설치되어 있지만, 필요한 구성 요소나 실행 파일 또는 어댑터가 빠져 있어요."
    else:
        basis = "conditional" if finding.cause != "confirmed" else "confirmed"
        why = result.user_detail
    return basis, why


_UNRELATED_REPAIRS = frozenset(
    {
        "reinstall_edge_client",
        "launch_installer",
        "restart_f5_services",
        "restart_vpn_services",
        "restart_f5_processes",
        "repair_wan_miniport",
        "install_root_certs",
        "netsh_reset",
    }
)


def _drop_unrelated_repairs(
    report: DiagnosisReport,
    chosen: dict[str, Advice],
    suppressed: list[tuple[str, str]],
) -> None:
    """Auth, policy, server TLS, or a physical/session cause does not justify PC repair."""
    explained = False
    for item in report.results:
        if str(item.facts.get("auth_cause") or ""):
            explained = True
        if str(item.facts.get("access_limit") or "") == "policy":
            explained = True
        if item.status == "suspect" and str(item.facts.get("cert_scope") or "") == "server_tls":
            explained = True
        if str(item.facts.get("session_limit") or "") == "yes":
            explained = True
        if str(item.facts.get("disconnect_cause") or "") == "physical":
            explained = True
    policy_internet = any(
        str(item.facts.get("internet_block") or "")
        in ("policy_possible", "full_tunnel", "full_tunnel_possible")
        for item in report.results
    )
    if explained:
        for aid in list(chosen):
            if aid in _UNRELATED_REPAIRS:
                suppressed.append(
                    (aid, "인증·정책·서버 TLS 또는 물리 단절이 현재 장애로 보이면, 관련 없는 재설치나 재시작은 권하지 않습니다.")
                )
                chosen.pop(aid, None)
    if policy_internet:
        for aid in ("flush_dns", "netsh_reset", "reinstall_edge_client", "restart_f5_services"):
            if aid in chosen:
                suppressed.append(
                    (aid, "외부 인터넷 제한이 고객사 정책 또는 Full Tunnel로 설명되면 PC 네트워크를 고치지 않습니다.")
                )
                chosen.pop(aid, None)


def _offer_collect_logs(
    report: DiagnosisReport,
    findings: list[Finding],
    chosen: dict[str, Advice],
    blocked: set[str],
) -> None:
    """When no PC repair is justified, point to support logs instead of a cause."""
    if chosen or "collect_logs" in blocked:
        return
    # VPN-premised destination checks were skipped — reconnect first, do not collect logs yet.
    if any(str(item.facts.get("vpn_gate") or "") for item in report.results):
        if not any(item.status in ("pc_issue", "suspect") for item in report.results):
            return
    reason = ""
    if any(item.relevance == "direct" and item.query_failed for item in findings):
        reason = "일부 항목을 확인하지 못했어요. 담당자가 확인할 수 있도록 기술지원 자료를 저장해 주세요."
    elif any(str(item.facts.get("auth_cause") or "") for item in report.results):
        reason = "로그인 인증에 문제가 있는 것으로 보여요. 비밀번호는 입력하지 말고 기술지원 자료를 저장해 담당자에게 전달해 주세요."
    elif any(str(item.facts.get("access_limit") or "") == "policy" for item in report.results):
        reason = "회사의 접속 제한으로 보여요. 기술지원 자료를 저장해 담당자에게 전달해 주세요."
    elif any(
        item.status == "suspect" and str(item.facts.get("cert_scope") or "") == "server_tls"
        for item in report.results
    ):
        reason = "VPN 서버 인증서 또는 중간 장비 문제일 수 있어요. 기술지원 자료를 저장해 주세요."
    elif any(
        item.id in ("tcp_vpn", "https_vpn", "tls_vpn") and item.status == "suspect"
        for item in report.results
    ):
        reason = "VPN 서버에 연결하는 과정에서 문제가 확인되었어요. 기술지원 자료를 저장해 담당자에게 전달해 주세요."
    elif any(str(item.facts.get("https_stage") or "") in ("http_status", "response") for item in report.results):
        reason = "서버는 응답했지만 추가 확인이 필요해요. 문제가 계속되면 기술지원 자료를 저장해 주세요."
    elif any(str(item.facts.get("log_related") or "") == "yes" for item in report.results):
        reason = "문제가 생긴 시각과 맞는 기록이 있어요. 기술지원 자료를 저장해 담당자에게 전달해 주세요."
    elif any(
        str(item.facts.get("internet_block") or "")
        in ("policy_possible", "full_tunnel", "full_tunnel_possible", "unconfirmed")
        for item in report.results
    ):
        reason = "외부 인터넷 접속이 회사 설정으로 제한되었을 수 있어요. 기술지원 자료를 저장해 담당자에게 확인해 주세요."
    elif any(
        str(item.facts.get("route_state") or "") in ("leftover", "missing", "possible_residual")
        for item in report.results
    ):
        reason = "네트워크 연결 경로를 확인해야 해요. 설정을 직접 바꾸지 말고 기술지원 자료를 저장해 주세요."
    elif any(str(item.facts.get("route_gap") or "") == "missing" for item in report.results):
        reason = "업무 시스템으로 가는 연결 경로를 확인하지 못했어요. 기술지원 자료를 저장해 주세요."
    elif any(
        item.status == "suspect" and str(item.facts.get("access_stage") or "") in ("tcp", "https", "http", "tls")
        for item in report.results
    ):
        reason = "사내 시스템 접속이 되지 않았어요. 서버나 접속 권한 문제일 수 있어요. 기술지원 자료를 저장해 주세요."
    elif any(str(item.facts.get("disconnect_cause") or "") for item in report.results):
        reason = "연결이 끊긴 기록이 있어요. 연결이 계속 끊기면 기술지원 자료를 저장해 담당자에게 전달해 주세요."
    elif any(str(item.facts.get("session_limit") or "") == "yes" for item in report.results):
        reason = "사용 시간 제한이나 서버 종료 기록이 있어요. 기술지원 자료를 저장해 담당자에게 확인해 주세요."
    if not reason:
        return
    spec = RECOVERY_ACTIONS["collect_logs"]
    chosen["collect_logs"] = Advice(
        action_id="collect_logs",
        spec=spec,
        reason=reason,
        basis="conditional",
        priority=_PRIORITY.get("collect_logs", 65),
    )


def _plan(
    report: DiagnosisReport,
    findings: list[Finding],
    case: CaseJudgment,
    blocked: set[str],
) -> tuple[list[Advice], list[tuple[str, str]]]:
    by_id = {r.id: r for r in report.results}
    chosen: dict[str, Advice] = {}
    claimed: set[str] = set()
    suppressed: list[tuple[str, str]] = []
    for finding in findings:
        result = by_id.get(finding.check_id)
        if result is None or finding.check_id in claimed:
            continue
        for aid in _mapped_actions(report.symptom_id, result):
            code, message = _reject(aid, result, finding, case, blocked)
            if code:
                suppressed.append((aid, message))
                if code == "cert-evidence" and any(
                    str(item.facts.get("cert_defect") or "") == "insufficient"
                    for item in report.results
                ):
                    continue
                if code in ("install-shape", "cert-remains"):
                    continue
                break
            spec = RECOVERY_ACTIONS[aid]
            basis, why = _reason(aid, result, finding, case)
            priority = _PRIORITY.get(aid, 90)
            prev = chosen.get(aid)
            if prev is None or priority < prev.priority:
                chosen[aid] = Advice(
                    action_id=aid,
                    spec=spec,
                    reason=why,
                    basis=basis,
                    priority=priority,
                )
            claimed.add(finding.check_id)
            break
    if case.product_absent and "reinstall_edge_client" in chosen:
        suppressed.append(("reinstall_edge_client", "미설치 상태와 삭제 후 재설치는 함께 권하지 않습니다"))
        chosen.pop("reinstall_edge_client", None)
    if case.product_partial and "launch_installer" in chosen and "reinstall_edge_client" in chosen:
        suppressed.append(("launch_installer", "부분 설치에는 설치와 재설치를 동시에 권하지 않습니다"))
        chosen.pop("launch_installer", None)
    _drop_unrelated_repairs(report, chosen, suppressed)
    _offer_collect_logs(report, findings, chosen, blocked)
    for aid, waits in _WAIT_FOR.items():
        if aid not in chosen:
            continue
        waiting_on = [other for other in waits if other in chosen]
        if not waiting_on:
            continue
        suppressed.append(
            (aid, "선행 작업 후 다시 진단한 뒤에 다음 복구를 결정합니다: " + ", ".join(waiting_on))
        )
        chosen.pop(aid, None)
    advice = sorted(chosen.values(), key=lambda a: (a.priority, a.action_id))
    return advice, suppressed


def _post_disconnect_gate(report: DiagnosisReport) -> str:
    if report.symptom_id != "post_disconnect_net":
        return ""
    for item in report.results:
        gate = str(item.facts.get("post_gate") or "")
        if gate:
            return gate
        gate = str(item.facts.get("vpn_gate") or "")
        if gate in ("post_connected", "post_unknown", "post_changed", "mismatch"):
            return gate
    tunnel = next((item for item in report.results if item.id == "vpn_tunnel_state"), None)
    if tunnel is not None:
        state = str(tunnel.facts.get("tunnel") or "")
        if state == "connected":
            return "post_connected"
        if str(tunnel.facts.get("mismatch") or "") == "yes":
            return "mismatch"
        if state and state != "disconnected":
            return "post_unknown"
    return ""


def _summary(report: DiagnosisReport, case: CaseJudgment) -> str:
    if report.cancelled:
        return (
            "점검이 중간에 중지되어 나머지 항목은 확인하지 못했어요. "
            "위쪽의 ‘다시 점검하기’를 눌러 다시 점검해 주세요."
        )
    post_gate = _post_disconnect_gate(report)
    if post_gate == "post_connected":
        return (
            "VPN이 연결된 상태에서는 VPN 종료 후 인터넷 문제를 판단하지 않았어요. "
            "VPN 프로그램에서 연결을 종료한 뒤 다시 점검해 주세요. "
            "이 프로그램은 VPN 연결을 종료하지 않아요."
        )
    if post_gate == "mismatch":
        return (
            "프로그램이 확인한 연결 상태와 선택하신 상태가 달라, VPN 종료 후 인터넷 문제는 점검하지 않았어요. "
            "VPN 프로그램에서 연결 상태를 다시 확인한 뒤 점검해 주세요."
        )
    if post_gate == "post_unknown":
        return (
            "VPN 연결이 종료되었는지 확인하지 못해 VPN 종료 후 인터넷 문제는 점검하지 않았어요. "
            "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요."
        )
    if post_gate == "post_changed" or any(
        str(item.facts.get("state_changed") or "") == "yes" for item in report.results
    ):
        return (
            "점검 도중 VPN 연결 상태가 바뀌어 이번 결과로 장애를 판단하거나 복구를 권하지 않아요. "
            "연결 상태를 확인한 뒤 다시 점검해 주세요."
        )
    vpn_gate = any(str(item.facts.get("vpn_gate") or "") for item in report.results)
    if vpn_gate and not any(item.status in ("pc_issue", "suspect") for item in report.results):
        gate = next(
            (str(item.facts.get("vpn_gate")) for item in report.results if item.facts.get("vpn_gate")),
            "disconnected",
        )
        if gate == "mismatch":
            return (
                "프로그램이 확인한 연결 상태와 선택하신 상태가 달라, VPN 연결이 필요한 항목은 점검하지 않았어요. "
                "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요. "
                "연결 자체가 되지 않으면 ‘VPN 연결 문제 검사하기’를 이용해 주세요."
            )
        if gate == "unknown":
            return (
                "VPN 연결 여부를 확인하지 못해, VPN 연결이 필요한 항목은 점검하지 않았어요. "
                "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요. "
                "연결 자체가 되지 않으면 ‘VPN 연결 문제 검사하기’를 이용해 주세요."
            )
        return (
            "VPN에 연결되어 있어야 확인할 수 있는 항목이라 이번에는 점검하지 않았어요. "
            "VPN에 연결한 뒤 다시 점검해 주세요. "
            "연결 자체가 되지 않으면 ‘VPN 연결 문제 검사하기’를 이용해 주세요."
        )
    observed = [
        f for f in case.findings if f.relevance == "direct" and f.observation in ("pc_issue", "suspect")
    ]
    parts: list[str] = []
    if observed:
        details = []
        for f in observed[:4]:
            detail = (f.detail or "").strip()
            details.append(detail if detail else f.label)
        parts.append(" ".join(details))
        repairs = [item for item in case.advice if item.action_id != "collect_logs"]
        if repairs:
            names = ", ".join(f"‘{item.spec.title}’" for item in repairs[:3])
            parts.append(f"아래에서 {names} 작업을 진행할 수 있어요.")
        elif any(item.action_id == "collect_logs" for item in case.advice):
            reason = next(item.reason for item in case.advice if item.action_id == "collect_logs")
            parts.append(reason)
        else:
            repeated = any(
                "같은 작업을 이미 실행했습니다" in message for _aid, message in case.suppressed
            )
            if repeated:
                parts.append(
                    "이 문제에 대한 복구 작업은 이미 진행했지만 문제가 아직 남아 있어요. "
                    "같은 작업을 다시 진행하지 않고, 담당자가 원인을 확인할 수 있도록 "
                    "기술지원 자료를 저장해 전달해 주세요."
                )
            else:
                parts.append(
                    "이 문제는 이 프로그램에서 바로 해결할 수 있는 방법이 확인되지 않았어요. "
                    "담당자가 원인을 확인할 수 있도록 기술지원 자료를 저장해 전달해 주세요."
                )
    extra = [
        f
        for f in case.findings
        if f.needs_input or f.query_failed or f.observation == "needs_admin" or f.skip_class in (
            "predecessor",
            "environment",
            "unspecified",
        ) or (f.skip_class == "optional" and f.check_id in _DESTINATION_SKIPS)
    ]
    if extra:
        pending = []
        for f in extra[:4]:
            if f.needs_input:
                pending.append(f"{f.label} 항목은 입력이 필요해요")
            elif f.skip_class == "predecessor":
                pending.append(f"{f.label} 항목은 앞 항목을 확인한 뒤에 점검할 수 있어요")
            elif f.skip_class in ("environment", "unspecified") or (
                f.skip_class == "optional" and f.check_id in _DESTINATION_SKIPS
            ):
                pending.append(f"{f.label} 항목은 이번에 점검하지 않았어요")
            elif f.query_failed:
                pending.append(f"{f.label} 항목은 확인하지 못했어요")
            elif f.observation == "needs_admin":
                pending.append(f"{f.label} 항목은 담당자 확인이 필요해요")
        if pending:
            parts.append("아직 결과를 알 수 없는 항목이 있어요. " + ". ".join(pending) + ".")
        if not observed:
            parts.append(
                "확인하지 못한 항목은 정상으로 볼 수 없어요. "
                "잠시 후 다시 점검하거나, 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요."
            )
    if not parts:
        unchecked = any(item.status in ("skip", "unknown") for item in report.results)
        if unchecked:
            parts.append("일부 항목은 점검하지 않았거나 확인하지 못해 그 상태는 알 수 없어요.")
        retry = (
            "VPN 연결을 종료한 상태에서 인터넷 사이트가 열리는지 확인해 주세요."
            if report.symptom_id == "post_disconnect_net"
            else "문제가 발생했던 작업을 다시 시도해 주세요."
        )
        parts.append(f"{retry} 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.")
    return "\n".join(parts)


def screen_kind(report: DiagnosisReport, *, after_recovery: bool = False) -> str:
    """A findings · C admin · D input · Q query · S incomplete · X cancelled · N clear · E after recovery."""
    if after_recovery:
        return "E"
    if report.cancelled:
        return "X"
    case = getattr(report, "judgment", None)
    if not isinstance(case, CaseJudgment):
        case = judge(report)
    if case.has_relevant_abnormal:
        return "A"
    if case.needs_input:
        return "D"
    if case.query_failed:
        return "Q"
    if case.incomplete:
        return "S"
    if case.needs_admin:
        return "C"
    return "N"


_HINT_RECOVERY = (
    ("재설치", "reinstall_edge_client"),
    ("설치 파일 실행", "launch_installer"),
    ("서비스 재시작", "restart_f5_services"),
    ("프로세스 재시작", "restart_f5_processes"),
    ("DNS 캐시 초기화", "flush_dns"),
    ("네트워크 초기화", "netsh_reset"),
    ("인증서 설치", "install_root_certs"),
    ("Miniport", "repair_wan_miniport"),
)


def visible_check_hint(result: CheckResult, allowed_actions: set[str] | frozenset[str] | None) -> str:
    """Check detail may explain a finding. It may not recommend a blocked recovery."""
    hint = (result.fix_hint or "").strip()
    if not hint or result.status == "ok":
        return ""
    allowed = set(allowed_actions or ())
    if result.fix_action and result.fix_action not in allowed:
        return ""
    for phrase, action_id in _HINT_RECOVERY:
        if phrase in hint and action_id not in allowed:
            return ""
    return hint


def allow_extra_tool(action_id: str, case: CaseJudgment) -> bool:
    """Collapsed extra tools cannot offer an action the planner rejected.

    Low-risk actions already appear in ``case.advice`` when evidence exists.
    Destructive, confirm-required, install, and policy actions stay out of the
    extra list so that path cannot bypass those conditions.
    """
    del action_id, case
    return False
