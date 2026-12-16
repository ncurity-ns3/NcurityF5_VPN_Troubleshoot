"""Separate observation, cause, and recovery advice.

Check status (ok / pc_issue / suspect / …) stays an observation.
Cause certainty and which recovery to offer are decided here, together with
the selected symptom. A single status value does not do both jobs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.diagnose import CheckResult, DiagnosisReport
from app.user_symptoms import RECOVERY_ACTIONS, RecoveryActionSpec, get_symptom

# Actions that change customer policy or Windows system configuration.
# Never offered from an observation alone.
_POLICY_ACTIONS = frozenset({"netsh_reset", "run_sfc", "run_dism_restore"})

_SERVICE_RESTARTS = frozenset({"restart_f5_services", "restart_vpn_services"})

# Missing user input — not a healthy result and not "no cause".
_INPUT_SKIP_IDS = frozenset(
    {
        "vpn_fqdn_config",
        "dns_vpn",
        "tcp_vpn",
        "https_vpn",
        "tls_vpn",
        "internal_target_user",
        "internal_target_config",
        "dns_user_target",
        "tcp_user_target",
        "https_user_target",
        "latency_user_target",
    }
)

_PRIORITY = {
    "install_root_certs": 10,
    "restart_f5_services": 20,
    "restart_vpn_services": 30,
    "restart_f5_processes": 40,
    "flush_dns": 50,
    "repair_wan_miniport": 60,
    "launch_installer": 70,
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
    needs_admin: bool = False
    has_relevant_abnormal: bool = False
    cause_confirmed: bool = False
    product_absent: bool = False
    product_partial: bool = False
    user_summary: str = ""

    @property
    def advice_pairs(self) -> list[tuple[RecoveryActionSpec, str]]:
        return [(a.spec, a.reason) for a in self.advice]


def judge(report: DiagnosisReport, blocked_actions: set[str] | frozenset[str] | None = None) -> CaseJudgment:
    blocked = set(blocked_actions or ())
    findings = [_assess(report.symptom_id, r) for r in report.results]
    absent, partial = _install_shape(report.results)
    case = CaseJudgment(
        findings=findings,
        needs_input=any(f.needs_input for f in findings),
        query_failed=any(f.query_failed for f in findings),
        needs_admin=any(f.observation == "needs_admin" for f in findings),
        has_relevant_abnormal=any(
            f.relevance == "direct" and f.observation in ("pc_issue", "suspect") for f in findings
        ),
        cause_confirmed=any(f.cause == "confirmed" for f in findings),
        product_absent=absent,
        product_partial=partial,
    )
    case.advice, case.suppressed = _plan(report, findings, case, blocked)
    case.user_summary = _summary(case)
    return case


def compare_reports(before: DiagnosisReport, after: DiagnosisReport) -> list[dict[str, str]]:
    """Before/after observation status for checks present in either report."""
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
        elif as_ in ("ok", "info") and bs in ("pc_issue", "suspect", "unknown"):
            change = "resolved"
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


def _blob(result: CheckResult) -> str:
    parts = [result.user_detail or "", result.tech_detail or "", result.fix_hint or ""]
    parts.extend(result.evidence or [])
    return "\n".join(parts)


def _is_service_disabled(result: CheckResult) -> bool:
    return "DISABLED" in _blob(result).upper()


def _install_shape(results: list[CheckResult]) -> tuple[bool, bool]:
    by_id = {r.id: r for r in results}
    presence = by_id.get("install_presence")
    absent = False
    if presence and presence.status == "pc_issue":
        text = presence.user_detail or ""
        absent = "설치되어 있지" in text or "미설치" in text
    partial = False
    if presence and presence.status == "suspect":
        partial = True
    if presence and presence.status == "ok":
        for cid in ("component_files", "client_binary"):
            other = by_id.get(cid)
            if other and other.status == "pc_issue":
                partial = True
    if absent:
        partial = False
    return absent, partial


def _assess(symptom_id: str, result: CheckResult) -> Finding:
    status = result.status
    guidance = result.id in _GUIDANCE_ONLY
    sym = get_symptom(symptom_id)
    in_symptom = bool(sym and result.id in sym.check_ids)
    if guidance or status in ("ok", "info"):
        relevance = "supporting" if in_symptom else "none"
    elif in_symptom and status in ("pc_issue", "suspect", "unknown", "skip", "needs_admin"):
        relevance = "direct"
    else:
        relevance = "none"

    needs_input = status == "skip" and result.id in _INPUT_SKIP_IDS
    query_failed = status == "unknown"

    cause = "not_cause"
    confidence = "none"
    recoverable = "none"
    if guidance or status in ("ok", "info"):
        cause = "not_cause"
    elif needs_input:
        cause = "not_cause"
        confidence = "none"
    elif query_failed:
        cause = "not_cause"
        confidence = "none"
    elif status == "needs_admin":
        cause = "not_cause"
        confidence = "none"
    elif result.id == "cert_sectigo_chain" and status == "pc_issue":
        cause = "confirmed"
        confidence = "high"
        recoverable = "direct"
    elif result.id == "install_presence" and status == "pc_issue":
        cause = "observation_only"
        confidence = "low"
        recoverable = "conditional"
    elif status == "pc_issue":
        cause = "candidate"
        confidence = "medium"
        recoverable = "direct"
    elif status == "suspect":
        cause = "candidate"
        confidence = "low"
        recoverable = "conditional"

    if _is_service_disabled(result):
        cause = "observation_only"
        confidence = "medium"
        recoverable = "none"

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
) -> str:
    """Return a rejection reason, or empty when the action may be advised."""
    spec = RECOVERY_ACTIONS.get(aid)
    if spec is None:
        return "알 수 없는 복구 작업"
    if aid in _POLICY_ACTIONS:
        return "고객사 정책이나 Windows 시스템 설정을 근거 없이 바꾸지 않습니다"
    if aid in blocked:
        return "같은 작업을 이미 실행했습니다. 상태가 끝나기 전에 반복하지 않습니다"
    if finding.needs_input or finding.query_failed:
        return "입력 누락이나 조회 실패만으로 복구를 권하지 않습니다"
    if result.status in ("ok", "info", "skip", "unknown", "needs_admin"):
        return "이 검사 결과만으로 복구를 권하지 않습니다"
    if aid in _SERVICE_RESTARTS and _is_service_disabled(result):
        return "비활성화된 서비스는 시작 유형을 바꾸지 않으면 시작할 수 없습니다"
    if aid == "reinstall_edge_client" and case.product_absent:
        return "설치되어 있지 않은 상태에서는 삭제 후 재설치를 권하지 않습니다"
    if aid == "launch_installer" and case.product_partial:
        return "일부가 이미 설치된 상태에서는 설치 파일만 다시 실행하지 않습니다"
    if spec.destructive and result.status != "pc_issue":
        return "위험 작업은 그 작업이 다루는 상태가 확인된 뒤에만 권합니다"
    if spec.requires_confirm and not spec.destructive and result.status != "pc_issue":
        return "확인이 필요한 작업은 해당 상태가 확인된 뒤에만 권합니다"
    if result.status == "suspect" and (spec.destructive or spec.requires_confirm):
        return "원인 후보만으로 위험하거나 확인이 필요한 작업을 권하지 않습니다"
    if finding.relevance != "direct":
        return "선택한 증상과 직접 관련되지 않습니다"
    return ""


def _reason(aid: str, result: CheckResult, finding: Finding) -> tuple[str, str]:
    if finding.cause == "confirmed":
        basis = "confirmed"
        why = f"확인된 원인입니다. {result.user_detail}"
    elif result.id == "install_presence" and finding.cause == "observation_only":
        basis = "conditional"
        why = (
            "Edge Client가 설치되어 있지 않습니다. 이것은 설치가 끝나지 않은 결과이며 "
            "설치 실패의 원인으로 단정하지 않습니다. 차단 요인이 없으면 설치 파일 실행을 시도할 수 있습니다."
        )
    elif aid == "flush_dns":
        basis = "conditional"
        why = (
            "이름 조회가 실패했습니다. PC DNS 손상으로 단정하지 않습니다. "
            "캐시 초기화는 연결을 끊지 않는 낮은 위험의 시도입니다."
        )
    elif aid == "repair_wan_miniport":
        basis = "conditional"
        why = (
            "WAN Miniport 이상이 확인되었습니다. 초기화 멈춤의 유일한 원인이라고 단정하지 않습니다. "
            "확인된 장치 상태에 대한 복구를 시도할 수 있습니다."
        )
    else:
        basis = "conditional" if finding.cause != "confirmed" else "confirmed"
        why = f"확인된 상태(원인 후보는 단정하지 않음): {result.user_detail}"
    return basis, why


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
            reason_no = _reject(aid, result, finding, case, blocked)
            if reason_no:
                suppressed.append((aid, reason_no))
                # Install shape can move to the other install action. Other rejections stop the list.
                if "설치된" in reason_no or "설치되어 있지" in reason_no:
                    continue
                break
            spec = RECOVERY_ACTIONS[aid]
            basis, why = _reason(aid, result, finding)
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
    # Install pair: absence keeps launch only. Partial install keeps reinstall only.
    if case.product_absent and "reinstall_edge_client" in chosen:
        suppressed.append(("reinstall_edge_client", "미설치 상태와 삭제 후 재설치는 함께 권하지 않습니다"))
        chosen.pop("reinstall_edge_client", None)
    if case.product_absent and "launch_installer" in chosen and "reinstall_edge_client" in chosen:
        chosen.pop("reinstall_edge_client", None)
    if case.product_partial and "launch_installer" in chosen and "reinstall_edge_client" in chosen:
        suppressed.append(("launch_installer", "부분 설치에는 설치와 재설치를 동시에 권하지 않습니다"))
        chosen.pop("launch_installer", None)
    advice = sorted(chosen.values(), key=lambda a: (a.priority, a.action_id))
    return advice, suppressed


def _summary(case: CaseJudgment) -> str:
    observed = [
        f for f in case.findings if f.relevance == "direct" and f.observation in ("pc_issue", "suspect")
    ]
    confirmed = [f for f in observed if f.cause == "confirmed"]
    candidates = [f for f in observed if f.cause in ("candidate", "observation_only")]
    lines: list[str] = []
    if observed:
        lines.append("확인된 상태:")
        for f in observed[:4]:
            lines.append(f"· {f.label}: {f.detail}")
    if confirmed:
        lines.append("원인: " + confirmed[0].detail)
    elif candidates:
        lines.append("원인: 위 상태를 이 증상의 근본 원인으로 단정하지 않습니다. 원인 후보로만 봅니다.")
    extra = [f for f in case.findings if f.needs_input or f.query_failed or f.observation == "needs_admin"]
    if extra:
        lines.append("추가 확인:")
        for f in extra[:3]:
            if f.needs_input:
                lines.append(f"· 입력 필요 — {f.label}")
            elif f.query_failed:
                lines.append(f"· 조회 실패 — {f.label} (정상이나 원인 없음으로 보지 않습니다)")
            elif f.observation == "needs_admin":
                lines.append(f"· 담당자 확인 — {f.label}")
    if not lines:
        lines.append(
            "실행한 검사에서는 이상 상태가 없습니다. "
            "이 결과가 증상 해소를 의미하지는 않습니다."
        )
    return "\n".join(lines)


def screen_kind(report: DiagnosisReport, *, after_recovery: bool = False) -> str:
    """A findings · C admin · D input · Q query failure · N clear · E after recovery."""
    if after_recovery:
        return "E"
    case = getattr(report, "judgment", None)
    if not isinstance(case, CaseJudgment):
        case = judge(report)
    if case.has_relevant_abnormal:
        return "A"
    if case.needs_input:
        return "D"
    if case.query_failed:
        return "Q"
    if case.needs_admin:
        return "C"
    return "N"


def allow_extra_tool(action_id: str, case: CaseJudgment) -> bool:
    """Collapsed extra tools cannot offer an action the planner rejected.

    Low-risk actions already appear in ``case.advice`` when evidence exists.
    Destructive, confirm-required, install, and policy actions stay out of the
    extra list so that path cannot bypass those conditions.
    """
    del action_id, case
    return False
