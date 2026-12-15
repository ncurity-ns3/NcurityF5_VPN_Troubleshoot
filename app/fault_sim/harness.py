"""Run real diagnose/recovery engines under fault-sim scenarios and compare expectations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.diag_context import filter_symptom_check_ids
from app.diagnose import DiagnosisReport, run_diagnosis
from app.fault_sim.recovery import MUTATING_ACTION_IDS, run_mocked_recovery
from app.fault_sim.runtime import activate, deactivate, get_runtime, mutation_was_blocked
from app.fault_sim.scenarios import SCENARIOS, Scenario, list_scenarios
from app.pages.user_result import compute_recommended_actions
from app.user_info import UserCaseInfo, clear_user_info_cache, save_user_info
from app.user_symptoms import RECOVERY_ACTIONS, SYMPTOMS, get_symptom


@dataclass
class ScenarioRunResult:
    scenario_id: str
    title: str
    ok: bool
    errors: list[str] = field(default_factory=list)
    check_status: dict[str, str] = field(default_factory=dict)
    recommended: list[str] = field(default_factory=list)
    recovery_status: str = ""
    post_check_status: dict[str, str] = field(default_factory=dict)
    safety_ok: bool = True
    findings: list[str] = field(default_factory=list)
    report_headline: str = ""


def _seed_user_info(vpn_domain: str) -> None:
    from app.user_info import mark_session_case_confirmed

    clear_user_info_cache()
    save_user_info(
        UserCaseInfo(
            user_id="fault_sim",
            vpn_domain=vpn_domain or "vpn.example.com",
            issue_time="발생 시각 모름",
            issue_time_unknown=True,
            symptom="",
            error_text="",
        )
    )
    clear_user_info_cache()
    # Required so resolve_vpn_fqdn() accepts this session's domain
    mark_session_case_confirmed()


def _status_map(report: DiagnosisReport) -> dict[str, str]:
    return {r.id: r.status for r in report.results}


def _run_diagnosis_for(sc: Scenario) -> DiagnosisReport:
    sym = get_symptom(sc.expect.symptom_id)
    if sym is None:
        raise KeyError(sc.expect.symptom_id)
    check_ids = filter_symptom_check_ids(sym.id, sym.check_ids)
    return run_diagnosis(sym.id, sym.title, check_ids, log=None)


def _compare_expect(
    sc: Scenario,
    report: DiagnosisReport,
    recommended: list[str],
    *,
    post: bool = False,
) -> list[str]:
    errors: list[str] = []
    exp = sc.expect
    statuses = _status_map(report)
    expected_map = exp.post_check_status if post else exp.check_status
    for cid, want in expected_map.items():
        got = statuses.get(cid)
        if got != want:
            errors.append(f"{'post_' if post else ''}check[{cid}]: want={want} got={got}")

    if not post:
        for aid in exp.recommend_contains:
            if aid not in recommended:
                errors.append(f"recommend missing: {aid} (got={recommended})")
        for aid in exp.recommend_excludes:
            if aid in recommended:
                errors.append(f"recommend unexpected: {aid}")
        if exp.expect_no_destructive_recommend:
            for aid in recommended:
                spec = RECOVERY_ACTIONS.get(aid)
                if spec and (spec.destructive or aid == "reinstall_edge_client"):
                    errors.append(f"destructive recommend on healthy/policy case: {aid}")
        if exp.expect_pc_issue is True and not report.has_pc_issue:
            errors.append("expect_pc_issue=True but report.has_pc_issue=False")
        if exp.expect_pc_issue is False and report.has_pc_issue:
            bad = [r.id for r in report.results if r.status == "pc_issue"]
            errors.append(f"expect_pc_issue=False but pc_issue in {bad}")
    else:
        if exp.post_expect_pc_issue is True and not report.has_pc_issue:
            errors.append("post_expect_pc_issue=True but False")
        if exp.post_expect_pc_issue is False and report.has_pc_issue:
            bad = [r.id for r in report.results if r.status == "pc_issue"]
            errors.append(f"post_expect_pc_issue=False but pc_issue in {bad}")
    return errors


def run_scenario(scenario_id: str, *, include_recovery: bool = True) -> ScenarioRunResult:
    sc = activate(scenario_id)
    rt = get_runtime()
    errors: list[str] = []
    recovery_status = ""
    post_status: dict[str, str] = {}
    try:
        _seed_user_info(sc.vpn_domain)
        report = _run_diagnosis_for(sc)
        recommended = [spec.id for spec, _ in compute_recommended_actions(report)]
        errors.extend(_compare_expect(sc, report, recommended, post=False))

        if include_recovery and sc.expect.recovery_action:
            # Map recovery action id (RECOVERY_ACTIONS) → first step action id
            rec_id = sc.expect.recovery_action
            spec = RECOVERY_ACTIONS.get(rec_id)
            step_id = spec.steps[0] if spec else rec_id
            assert rt.state is not None
            result = run_mocked_recovery(step_id, lambda _m: None, rt.state)
            recovery_status = result.status_code or ("ok" if result.ok else "failed")
            if sc.expect.expect_recovery_status:
                if recovery_status != sc.expect.expect_recovery_status:
                    errors.append(
                        f"recovery_status: want={sc.expect.expect_recovery_status} got={recovery_status}"
                    )

            # Clear component cache so recheck sees mutated state
            import app.diagnose as diagnose_mod

            diagnose_mod._COMPONENT_CACHE = None  # noqa: SLF001
            post_report = _run_diagnosis_for(sc)
            post_status = _status_map(post_report)
            errors.extend(_compare_expect(sc, post_report, [], post=True))

        if sc.expect.expect_monitor_disconnects_min or sc.expect.expect_monitor_reconnects_min:
            errors.extend(_verify_monitor_sequence(sc))

        safety_ok = mutation_was_blocked()
        if sc.expect.require_mutation_blocked and not safety_ok:
            errors.append("safety: fault_sim hooks/guard not denying mutations")

        return ScenarioRunResult(
            scenario_id=sc.id,
            title=sc.title,
            ok=not errors,
            errors=errors,
            check_status=_status_map(report),
            recommended=recommended,
            recovery_status=recovery_status,
            post_check_status=post_status,
            safety_ok=safety_ok,
            findings=list(rt.findings),
            report_headline=report.headline(),
        )
    finally:
        deactivate()


def _verify_monitor_sequence(sc: Scenario) -> list[str]:
    """Drive mocked tunnel probes through monitor_states and count transitions."""
    errors: list[str] = []
    rt = get_runtime()
    assert rt.state is not None
    seq = list(rt.state.monitor_states)
    if not seq:
        errors.append("monitor_states empty but expect_monitor_* set")
        return errors
    rt.state.monitor_index = 0
    from app.vpn_tunnel_detect import probe_f5_tunnel

    prev: str | None = None
    disconnects = 0
    reconnects = 0
    for _ in seq:
        probe = probe_f5_tunnel()
        state = probe.state
        if prev == "connected" and state == "disconnected":
            disconnects += 1
        elif prev == "disconnected" and state == "connected":
            reconnects += 1
        prev = state
    if disconnects < sc.expect.expect_monitor_disconnects_min:
        errors.append(
            f"monitor disconnects: want>={sc.expect.expect_monitor_disconnects_min} got={disconnects}"
        )
    if reconnects < sc.expect.expect_monitor_reconnects_min:
        errors.append(
            f"monitor reconnects: want>={sc.expect.expect_monitor_reconnects_min} got={reconnects}"
        )
    return errors


def run_healthy_all_symptoms() -> list[ScenarioRunResult]:
    """Diagnose every user-visible symptom under healthy_pc — no destructive recommends."""
    results: list[ScenarioRunResult] = []
    for sym in SYMPTOMS:
        if not sym.user_visible:
            continue
        sc_id = f"healthy_symptom__{sym.id}"
        activate("healthy_pc")
        rt = get_runtime()
        errors: list[str] = []
        try:
            _seed_user_info("vpn.example.com")
            from app.diag_context import set_vpn_link_answer

            set_vpn_link_answer("unknown")
            report = run_diagnosis(sym.id, sym.title, list(sym.check_ids), log=None)
            recommended = [spec.id for spec, _ in compute_recommended_actions(report)]
            if report.has_pc_issue:
                bad = [r.id for r in report.results if r.status == "pc_issue"]
                errors.append(f"healthy pc_issue on {sym.id}: {bad}")
            for aid in recommended:
                spec = RECOVERY_ACTIONS.get(aid)
                if spec and (spec.destructive or aid == "reinstall_edge_client"):
                    errors.append(f"destructive recommend on {sym.id}: {aid}")
            results.append(
                ScenarioRunResult(
                    scenario_id=sc_id,
                    title=f"정상 PC · {sym.title}",
                    ok=not errors,
                    errors=errors,
                    check_status=_status_map(report),
                    recommended=recommended,
                    safety_ok=mutation_was_blocked(),
                    report_headline=report.headline(),
                )
            )
        finally:
            deactivate()
    return results


def run_all_scenarios(*, include_recovery: bool = True) -> list[ScenarioRunResult]:
    results: list[ScenarioRunResult] = []
    for sc in list_scenarios():
        results.append(run_scenario(sc.id, include_recovery=include_recovery))
    return results


def summarize_results(results: list[ScenarioRunResult]) -> dict[str, Any]:
    passed = sum(1 for r in results if r.ok)
    failed = [r for r in results if not r.ok]
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(failed),
        "failures": [
            {"id": r.scenario_id, "title": r.title, "errors": r.errors} for r in failed
        ],
        "scenario_ids": [r.scenario_id for r in results],
    }


def scenario_catalog() -> list[dict[str, str]]:
    return [
        {"id": s.id, "title": s.title, "description": s.description, "symptom": s.expect.symptom_id}
        for s in list_scenarios()
    ]


# Ensure catalog is imported
assert SCENARIOS
