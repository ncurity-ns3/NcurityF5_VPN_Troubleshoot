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


def _seed_user_info(vpn_domain: str, issue_time: str = "", error_text: str = "") -> None:
    from app.user_info import mark_session_case_confirmed

    clear_user_info_cache()
    known = bool((issue_time or "").strip())
    save_user_info(
        UserCaseInfo(
            user_id="fault_sim",
            vpn_domain=vpn_domain or "vpn.example.com",
            issue_time=issue_time if known else "발생 시각 모름",
            issue_time_unknown=not known,
            symptom="",
            error_text=error_text,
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
        for aid in exp.post_recommend_contains:
            if aid not in recommended:
                errors.append(f"post_recommend missing: {aid} (got={recommended})")
        for aid in exp.post_recommend_excludes:
            if aid in recommended:
                errors.append(f"post_recommend unexpected: {aid}")
    return errors


def run_scenario(scenario_id: str, *, include_recovery: bool = True) -> ScenarioRunResult:
    sc = activate(scenario_id)
    rt = get_runtime()
    errors: list[str] = []
    recovery_status = ""
    post_status: dict[str, str] = {}
    try:
        _seed_user_info(sc.vpn_domain, sc.issue_time, sc.error_text)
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
            post_recommended = [spec.id for spec, _ in compute_recommended_actions(post_report)]
            errors.extend(_compare_expect(sc, post_report, post_recommended, post=True))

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


# Full per-check expectations for healthy_pc (exact status match for every check that runs).
# Input-skip / policy-info / needs_admin cases are listed explicitly — unexpected
# suspect|unknown|skip|pc_issue on any other check → FAIL.
_HEALTHY_CHECK_EXPECT: dict[str, dict[str, str]] = {
    "install_update_fail": {
        "install_presence": "ok",
        "component_files": "ok",
        "installer_signature": "skip",
        "cert_sectigo_chain": "ok",
        "windows_installer": "ok",
        "install_transaction": "ok",
        "install_reboot_wait": "ok",
        "install_storage": "ok",
        "msi_product_events": "ok",
        "installer_file_health": "skip",
        "leftover_install": "info",
        "security_install_block": "info",
        "admin_elevation": "ok",
        "update_fail_hint": "info",
    },
    "not_running": {
        "install_presence": "ok",
        "client_binary": "ok",
        "component_files": "ok",
        "f5_services": "ok",
        "process_runtime": "ok",
        "app_launch_crash": "ok",
        "security_install_block": "info",
        "vpn_adapter": "ok",
    },
    "login_page_fail": {
        "vpn_fqdn_config": "ok",
        "dns_vpn": "ok",
        "tcp_vpn": "ok",
        "https_vpn": "ok",
        "tls_vpn": "ok",
        "proxy_settings": "ok",
        "error_message_hint": "skip",
    },
    "auth_fail": {
        "auth_policy_guidance": "needs_admin",
        "error_message_hint": "skip",
    },
    "stuck_initializing": {
        "install_presence": "ok",
        "component_files": "ok",
        "f5_services": "ok",
        "os_vpn_services": "ok",
        "wan_miniport_hint": "ok",
        "vpn_adapter": "ok",
        "vpn_tunnel_state": "info",
        "tunnel_init_hint": "info",
        "bigip_possible_hint": "info",
        "error_message_hint": "skip",
    },
    "browser_vpn": {
        "install_presence": "ok",
        "component_files": "ok",
        "vpn_fqdn_config": "ok",
        "dns_vpn": "ok",
        "tcp_vpn": "ok",
        "https_vpn": "ok",
        "tls_vpn": "ok",
        "proxy_settings": "ok",
        "vpn_adapter": "ok",
        "endpoint_inspect_hint": "info",
        "browser_helper_hint": "info",
        "error_message_hint": "skip",
    },
    "no_internet_after": {
        # Harness connects the tunnel for VPN-premised healthy sweeps.
        "vpn_tunnel_state": "ok",
        "vpn_adapter": "ok",
        "routing_default": "ok",
        "dns_public": "ok",
        "https_public": "ok",
        "proxy_settings": "ok",
        "internet_basic": "ok",
        "policy_internet_note": "info",
    },
    "no_internal": {
        "vpn_tunnel_state": "ok",
        "vpn_adapter": "ok",
        "internal_target_user": "skip",
        "dns_user_target": "skip",
        "tcp_user_target": "skip",
        "https_user_target": "skip",
        "proxy_settings": "ok",
        "acl_admin_hint": "info",
    },
    "disconnect_reconnect": {
        "vpn_tunnel_state": "info",
        "f5_services": "ok",
        "os_vpn_services": "ok",
        "vpn_adapter": "ok",
        "proxy_settings": "ok",
        "reconnect_hint": "info",
        "session_admin_hint": "info",
        "error_message_hint": "skip",
    },
    "slow": {
        "vpn_tunnel_state": "ok",
        "vpn_adapter": "ok",
        "latency_dns": "ok",
        "latency_https": "ok",
        "proxy_settings": "ok",
        "routing_default": "ok",
        "slow_scope_note": "info",
    },
    "post_disconnect_net": {
        "vpn_tunnel_state": "info",
        "routing_default": "ok",
        "dns_public": "ok",
        "https_public": "ok",
        "proxy_settings": "ok",
        "internet_basic": "ok",
        "post_disconnect_net_hint": "info",
    },
    "other_error": {
        "error_message_hint": "skip",
        "vpn_fqdn_config": "ok",
        "dns_vpn": "ok",
        "https_vpn": "ok",
        "proxy_settings": "ok",
        "component_files": "ok",
        "vpn_adapter": "ok",
    },
}


def _assert_healthy_statuses(symptom_id: str, statuses: dict[str, str]) -> list[str]:
    errors: list[str] = []
    expected = _HEALTHY_CHECK_EXPECT.get(symptom_id)
    if expected is None:
        errors.append(f"healthy[{symptom_id}]: no per-check expectation table")
        for cid, got in statuses.items():
            if got in ("suspect", "unknown", "pc_issue"):
                errors.append(f"healthy[{symptom_id}].{cid}: unexpected {got}")
        return errors
    for cid, want in expected.items():
        got = statuses.get(cid)
        if got != want:
            errors.append(f"healthy[{symptom_id}].{cid}: want={want} got={got}")
    for cid, got in statuses.items():
        if cid not in expected:
            errors.append(f"healthy[{symptom_id}].{cid}: unexpected check status={got}")
    return errors


def run_healthy_all_symptoms() -> list[ScenarioRunResult]:
    """Diagnose every user-visible symptom under healthy_pc with per-check expectations."""
    from app.diag_context import (
        SLOW_SCOPE_INTERNET,
        filter_symptom_check_ids,
        set_slow_scope,
        set_vpn_link_answer,
    )

    results: list[ScenarioRunResult] = []
    for sym in SYMPTOMS:
        if not sym.user_visible:
            continue
        sc_id = f"healthy_symptom__{sym.id}"
        activate("healthy_pc")
        errors: list[str] = []
        try:
            _seed_user_info("vpn.example.com")
            # VPN-premised symptoms need a connected tunnel so destination checks run.
            # post_disconnect_net intentionally stays disconnected.
            if sym.id in ("no_internet_after", "no_internal", "slow"):
                from app.fault_sim.runtime import get_runtime

                st = get_runtime().state
                if st is not None:
                    st.vpn_connected = True
                set_vpn_link_answer("connected")
            elif sym.id == "post_disconnect_net":
                set_vpn_link_answer("disconnected")
            else:
                set_vpn_link_answer("unknown")
            if sym.id == "slow":
                set_slow_scope(SLOW_SCOPE_INTERNET)
            check_ids = filter_symptom_check_ids(sym.id, sym.check_ids)
            report = run_diagnosis(sym.id, sym.title, check_ids, log=None)
            statuses = _status_map(report)
            # Fail hard if mock implementation errors appear in tech details
            for r in report.results:
                blob = f"{r.user_detail} {r.tech_detail} {r.fix_hint}"
                for token in ("setsockopt", "NotImplementedError", "AttributeError", "fault_sim: use mock_urlopen"):
                    if token in blob and r.status in ("suspect", "unknown", "pc_issue"):
                        errors.append(f"mock/impl error leaked into {r.id}: {token}")
            errors.extend(_assert_healthy_statuses(sym.id, statuses))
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
                    check_status=statuses,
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


def _expected_checks_for(scenario_id: str) -> dict[str, str]:
    if scenario_id.startswith("healthy_symptom__"):
        sym = scenario_id[len("healthy_symptom__") :]
        return dict(_HEALTHY_CHECK_EXPECT.get(sym, {}))
    sc = SCENARIOS.get(scenario_id)
    if sc is None:
        return {}
    return dict(sc.expect.check_status)


def summarize_results(results: list[ScenarioRunResult]) -> dict[str, Any]:
    passed = sum(1 for r in results if r.ok)
    failed = [r for r in results if not r.ok]
    details: list[dict[str, Any]] = []
    for r in results:
        expected = _expected_checks_for(r.scenario_id)
        cmp_rows = []
        keys = sorted(set(expected) | set(r.check_status))
        for cid in keys:
            want = expected.get(cid)
            got = r.check_status.get(cid)
            cmp_rows.append({"id": cid, "expected": want, "actual": got, "match": want is None or want == got})
        details.append(
            {
                "id": r.scenario_id,
                "title": r.title,
                "ok": r.ok,
                "errors": list(r.errors),
                "checks": cmp_rows,
                "recommended": list(r.recommended),
            }
        )
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(failed),
        "failures": [
            {"id": r.scenario_id, "title": r.title, "errors": r.errors} for r in failed
        ],
        "scenario_ids": [r.scenario_id for r in results],
        "details": details,
    }


def scenario_catalog() -> list[dict[str, str]]:
    return [
        {"id": s.id, "title": s.title, "description": s.description, "symptom": s.expect.symptom_id}
        for s in list_scenarios()
    ]


# Ensure catalog is imported
assert SCENARIOS
