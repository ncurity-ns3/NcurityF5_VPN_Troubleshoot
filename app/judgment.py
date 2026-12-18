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
        incomplete=any(f.skip_class in ("predecessor", "environment", "unspecified") for f in findings),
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
    else:
        case.advice, case.suppressed = _plan(report, findings, case, blocked)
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


def execution_allowed(
    report: DiagnosisReport | None,
    action_id: str,
    *,
    blocked: set[str] | frozenset[str] | None = None,
    reboot_hold: set[str] | frozenset[str] | None = None,
    stale: bool = False,
) -> tuple[bool, str]:
    """Whether this action is still an allowed recommendation on the current report."""
    if report is None:
        return False, "현재 진단 결과가 없습니다."
    if stale:
        return False, "입력 정보가 바뀐 이전 진단 결과로는 복구를 실행하지 않습니다."
    if report.cancelled:
        return False, "중지된 진단 결과로는 복구를 실행하지 않습니다."
    held = set(reboot_hold or ())
    if action_id in held:
        return False, "재부팅 전에는 이 후속 복구를 실행하지 않습니다."
    case = judge(report, blocked_actions=set(blocked or ()) | held)
    if not any(item.action_id == action_id for item in case.advice):
        return False, "현재 진단에서 허용된 권고가 아닙니다."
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
        why = f"확인된 원인입니다. 대상 파일 {target}의 서명 오류와 인증서 상태가 일치합니다."
    elif aid == "launch_installer":
        basis = "conditional"
        why = (
            "Edge Client가 설치되어 있지 않습니다. "
            "설치가 끝나지 않은 상태일 수 있어 설치 파일 실행을 안내합니다."
        )
        if case.installer_checked == "not_checked":
            why += " Windows Installer, 재부팅 대기, 보안 정책은 이번 검사에서 확인하지 않았습니다."
        elif case.installer_checked == "available":
            why += " Windows Installer는 사용 가능한 것으로 확인되었습니다. 재부팅 대기와 보안 정책은 별도로 확인하지 않았습니다."
    elif aid == "flush_dns":
        basis = "conditional"
        why = (
            "이름 조회에 실패했습니다. DNS 캐시 초기화는 연결을 끊지 않는 안전한 시도입니다."
        )
    elif aid == "repair_wan_miniport":
        basis = "conditional"
        why = (
            "WAN Miniport 장치 이상이 확인되었습니다. "
            "확인된 장치 상태에 대한 복구를 시도할 수 있습니다."
        )
    elif aid == "reinstall_edge_client":
        basis = "conditional"
        why = (
            "제품이 설치되어 있고 구성 요소·실행 파일·어댑터 중 확인된 누락이 있습니다. "
            "부분 설치만으로 결정한 것은 아닙니다."
        )
    else:
        basis = "conditional" if finding.cause != "confirmed" else "confirmed"
        why = f"확인된 내용: {result.user_detail}"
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
        reason = "일부 항목을 확인하지 못했습니다. PC 설정을 바꾸기 전에 기술지원 자료를 모아 주세요."
    elif any(str(item.facts.get("auth_cause") or "") for item in report.results):
        reason = "계정·OTP·정책 문제로 보입니다. 비밀번호는 받지 않으며 기술지원 자료만 모읍니다."
    elif any(str(item.facts.get("access_limit") or "") == "policy" for item in report.results):
        reason = "접속 제한이 정책으로 보입니다. PC 재설치 대신 기술지원 자료를 모아 주세요."
    elif any(
        item.status == "suspect" and str(item.facts.get("cert_scope") or "") == "server_tls"
        for item in report.results
    ):
        reason = "서버 인증서 또는 중간 장비 문제일 수 있습니다. 기술지원 자료를 모아 주세요."
    elif any(
        item.id in ("tcp_vpn", "https_vpn", "tls_vpn") and item.status == "suspect"
        for item in report.results
    ):
        reason = "연결 단계에서 문제가 보였으나 PC 설정만의 문제로 보이지는 않습니다. 기술지원 자료를 모아 주세요."
    elif any(str(item.facts.get("https_stage") or "") in ("http_status", "redirect", "response") for item in report.results):
        reason = "서버가 응답했습니다. 연결 실패로 보지 않으며 추가 확인을 위해 자료를 모을 수 있습니다."
    elif any(str(item.facts.get("log_related") or "") == "yes" for item in report.results):
        reason = "장애 시각과 맞는 기록이 있습니다. 정상 서비스는 재시작하지 않고 자료를 모아 주세요."
    elif any(
        str(item.facts.get("internet_block") or "")
        in ("policy_possible", "full_tunnel", "full_tunnel_possible", "unconfirmed")
        for item in report.results
    ):
        reason = "외부 인터넷 제한이 회사 정책이거나 VPN 방식일 수 있습니다. PC 설정을 바꾸지 말고 자료를 모아 주세요."
    elif any(
        str(item.facts.get("route_state") or "") in ("leftover", "missing", "possible_residual")
        for item in report.results
    ):
        reason = "경로 설정에 확인이 필요합니다. 임의로 지우지 말고 기술지원 자료를 모아 주세요."
    elif any(str(item.facts.get("route_gap") or "") == "missing" for item in report.results):
        reason = "목적지 경로를 확인하지 못했습니다. 경로를 임의로 지우지 말고 기술지원 자료를 모아 주세요."
    elif any(
        item.status == "suspect" and str(item.facts.get("access_stage") or "") in ("tcp", "https", "http", "tls")
        for item in report.results
    ):
        reason = "사내 접속 실패가 서버·권한 문제일 수 있습니다. PC 재설치 대신 기술지원 자료를 모아 주세요."
    elif any(str(item.facts.get("disconnect_cause") or "") for item in report.results):
        reason = "끊김 기록이 있습니다. 한 번의 조회로 원인을 확정하지 않으며 기술지원 자료를 모아 주세요."
    elif any(str(item.facts.get("session_limit") or "") == "yes" for item in report.results):
        reason = "세션·유휴 제한은 회사 정책일 수 있습니다. PC를 재시작하지 말고 자료를 모아 주세요."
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


def _summary(report: DiagnosisReport, case: CaseJudgment) -> str:
    if report.cancelled:
        return (
            "점검이 중지되어 결과가 완전하지 않습니다. "
            "실행하지 않은 항목은 정상으로 보지 않으며, 이 결과만으로 복구를 진행하지 마세요."
        )
    vpn_gate = any(str(item.facts.get("vpn_gate") or "") for item in report.results)
    if vpn_gate and not any(item.status in ("pc_issue", "suspect") for item in report.results):
        gate = next(
            (str(item.facts.get("vpn_gate")) for item in report.results if item.facts.get("vpn_gate")),
            "disconnected",
        )
        if gate == "mismatch":
            return (
                "확인된 문제:\n"
                "· VPN 연결 상태가 확실하지 않습니다.\n\n"
                "사용자가 수행해야 하는 작업:\n"
                "· VPN 프로그램에서 연결 여부를 다시 확인한 뒤 점검을 다시 실행해 주세요.\n\n"
                "추가 점검이 필요한 사항:\n"
                "· 연결이 안 되면 ‘VPN 연결이 안 돼요’ 검사를 이용해 주세요."
            )
        return (
            "확인된 문제:\n"
            "· VPN이 연결되지 않은 상태입니다.\n\n"
            "사용자가 수행해야 하는 작업:\n"
            "· VPN에 연결한 뒤 다시 점검해 주세요.\n\n"
            "추가 점검이 필요한 사항:\n"
            "· 연결 자체에 문제가 있으면 ‘VPN 연결이 안 돼요’ 검사를 이용해 주세요."
        )
    observed = [
        f for f in case.findings if f.relevance == "direct" and f.observation in ("pc_issue", "suspect")
    ]
    confirmed = [f for f in observed if f.cause == "confirmed"]
    lines: list[str] = []
    if observed:
        lines.append("확인된 문제:")
        for f in observed[:4]:
            lines.append(f"· {f.label}: {f.detail}")
    if confirmed:
        lines.append("사용자가 수행해야 하는 작업:")
        lines.append(f"· {confirmed[0].detail}")
    elif observed:
        lines.append("사용자가 수행해야 하는 작업:")
        lines.append("· 아래 권장 방법을 확인하거나, 증상이 계속되면 기술지원 자료를 저장해 주세요.")
    extra = [
        f
        for f in case.findings
        if f.needs_input or f.query_failed or f.observation == "needs_admin" or f.skip_class in (
            "predecessor",
            "environment",
            "unspecified",
        )
    ]
    if extra:
        lines.append("추가 점검이 필요한 사항:")
        for f in extra[:4]:
            if f.needs_input:
                lines.append(f"· 입력이 필요합니다 — {f.label}")
            elif f.skip_class == "predecessor":
                lines.append(f"· 앞 단계 확인이 필요해 아직 검사하지 않음 — {f.label}")
            elif f.skip_class == "environment":
                lines.append(f"· 지금 환경에서는 검사하지 않음 — {f.label}")
            elif f.skip_class == "unspecified":
                lines.append(f"· 검사하지 않음 — {f.label}")
            elif f.query_failed:
                lines.append(f"· 확인하지 못함 — {f.label} (정상으로 보지 않습니다)")
            elif f.observation == "needs_admin":
                lines.append(f"· 담당자 확인 — {f.label}")
    if not lines:
        lines.append(
            "실행한 검사에서는 이상 상태가 없습니다. "
            "이 결과가 증상이 해결되었다는 뜻은 아닙니다."
        )
    return "\n".join(lines)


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
