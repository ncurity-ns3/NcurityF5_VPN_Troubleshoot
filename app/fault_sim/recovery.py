"""Mock recovery layer — never mutates the real OS."""

from __future__ import annotations

from typing import Callable

from app.actions import ActionResult
from app.fault_sim.state import EnvState, healthy_state

LogFn = Callable[[str], None]

# Action IDs that must never fall through to real implementations while sim is active.
MUTATING_ACTION_IDS: frozenset[str] = frozenset(
    {
        "remove_edge_client",
        "reinstall_edge_client",
        "launch_verified_installer",
        "remove_miniports",
        "rescan_devices",
        "repair_wan_miniports",
        "restart_vpn_services",
        "restart_f5_services",
        "restart_f5_processes",
        "flush_dns",
        "run_sfc",
        "run_dism_scan",
        "run_dism_restore",
        "netsh_reset",
        "install_root_certs",
        "reboot_now",
    }
)


def _apply_success_fix(state: EnvState, action_id: str) -> None:
    """Mutate simulated state after a successful recovery (unless persist)."""
    if state.recovery_outcome == "persist":
        if action_id == "install_root_certs" and "sectigo_trust" in state.persist_faults:
            state.certs_present = True
            state.cert_query_fail = False
        return
    if action_id in ("restart_f5_services", "restart_f5_processes"):
        state.f5_ci_service = ("RUNNING", "AUTO")
        for k in list(state.f5_optional_services):
            st, start = state.f5_optional_services[k]
            if start != "DISABLED":
                state.f5_optional_services[k] = ("RUNNING", start)
    elif action_id == "restart_vpn_services":
        for k in list(state.os_vpn_services):
            st, start = state.os_vpn_services[k]
            if start != "DISABLED":
                state.os_vpn_services[k] = ("RUNNING", start)
    elif action_id in ("repair_wan_miniports", "remove_miniports", "rescan_devices"):
        state.wan_miniports = healthy_state().wan_miniports
        state.wan_query_fail = False
        state.wan_parse_fail = False
    elif action_id == "install_root_certs":
        state.certs_present = True
        state.cert_query_fail = False
        state.sectigo_trust_error_evidence = False
    elif action_id == "flush_dns":
        state.dns_vpn_ok = True
        state.dns_public_ok = True
        state.internal_dns_ok = True
    elif action_id in ("reinstall_edge_client", "launch_verified_installer", "remove_edge_client"):
        if action_id == "remove_edge_client":
            state.edge_installed = False
            state.edge_registered = False
            state.edge_binary_present = False
            state.missing_components = [
                "Network Access",
                "Application Tunnels",
                "Component Installer",
            ]
            state.f5_ci_service = ("MISSING", "")
        else:
            healthy = healthy_state()
            state.edge_installed = True
            state.edge_registered = True
            state.edge_binary_present = True
            state.missing_components = []
            state.f5_ci_service = healthy.f5_ci_service
            state.f5_optional_services = healthy.f5_optional_services
            state.wan_miniports = healthy.wan_miniports


def blocked_recovery_result(action_id: str, reason: str) -> ActionResult:
    return ActionResult(
        False,
        f"fault_sim 차단: {action_id} — {reason}",
        status_code="failed",
    )


def run_mocked_recovery(action_id: str, log: LogFn, state: EnvState) -> ActionResult:
    """Execute recovery against simulated state only."""
    outcome = (state.recovery_outcome or "success").strip().lower()
    log(f"[fault_sim] 모의 복구 실행: {action_id} (outcome={outcome})")

    if outcome == "cancel":
        log("[fault_sim] 사용자가 복구를 취소했습니다 (모의).")
        return ActionResult(False, "사용자 취소 (모의)", status_code="cancelled")

    if outcome == "fail":
        log("[fault_sim] 복구 명령 실패 (모의) — 시스템 상태 변경 없음.")
        return ActionResult(False, "모의 복구 명령 실패", status_code="failed")

    if outcome == "partial":
        log("[fault_sim] 일부 복구만 성공 (모의).")
        return ActionResult(False, "일부 복구 실패 (모의)", status_code="partial")

    if outcome == "reboot":
        _apply_success_fix(state, action_id)
        log("[fault_sim] 복구 명령 성공 — 재부팅 필요 (모의).")
        return ActionResult(True, "모의 복구 완료 · 재부팅 필요", status_code="reboot_needed")

    if outcome == "persist":
        _apply_success_fix(state, action_id)
        log("[fault_sim] 복구 명령은 성공했으나 장애 상태 유지 (모의).")
        return ActionResult(True, "모의 복구 명령 성공 · 장애 지속", status_code="ok")

    _apply_success_fix(state, action_id)
    log("[fault_sim] 복구 성공 — 모의 환경 상태 갱신됨.")
    return ActionResult(True, "모의 복구 성공", status_code="ok")


def wrap_actions(
    actions_dict: dict,
    get_state: Callable[[], EnvState | None],
    record_block: Callable[[str], None],
) -> dict:
    """Replace mutating ACTIONS — never fall through to real implementations."""
    wrapped = dict(actions_dict)

    def _make(aid: str):
        def _fn(log: LogFn, *args, **kwargs) -> ActionResult:
            from app.fault_sim.runtime import (
                mutations_allowed,
                recovery_execution_allowed,
            )

            # Absolute deny of real OS mutation path
            if mutations_allowed():
                # Should not happen while wrappers are installed; still never call original.
                record_block(aid)
                log(f"[fault_sim] 차단: mutations_allowed 이상 상태 — '{aid}' 원본 실행 금지")
                return blocked_recovery_result(aid, "mutations_allowed unexpectedly true")

            if not recovery_execution_allowed():
                record_block(aid)
                log(
                    f"[fault_sim] 차단: 모의 상태/후킹 미준비 — '{aid}' 실제·모의 복구 모두 거부"
                )
                return blocked_recovery_result(aid, "hooks/state not ready")

            st = get_state()
            if st is None:
                record_block(aid)
                log(f"[fault_sim] 차단: 시나리오 상태 없음 — '{aid}'")
                return blocked_recovery_result(aid, "no scenario state")

            return run_mocked_recovery(aid, log, st)

        return _fn

    for aid in MUTATING_ACTION_IDS:
        if aid in wrapped:
            wrapped[aid] = _make(aid)
    return wrapped
