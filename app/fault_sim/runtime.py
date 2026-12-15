"""Fault-sim activation — env flag, hooks, scenario state lifecycle."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from app.fault_sim.hooks import get_hook_bundle, install_hooks, uninstall_hooks
from app.fault_sim.scenarios import Scenario, get_scenario
from app.fault_sim.state import EnvState


@dataclass
class FaultSimRuntime:
    active: bool = False
    scenario_id: str = ""
    state: EnvState | None = None
    findings: list[str] = field(default_factory=list)


_RT = FaultSimRuntime()


def get_runtime() -> FaultSimRuntime:
    return _RT


def is_active() -> bool:
    return bool(_RT.active)


def _clear_component_cache() -> None:
    try:
        import app.diagnose as diagnose_mod

        diagnose_mod._COMPONENT_CACHE = None  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass


def activate(scenario_id: str) -> Scenario:
    """Activate fault-sim for a scenario. Safe to call repeatedly (resets state)."""
    sc = get_scenario(scenario_id)
    if sc is None:
        raise KeyError(f"unknown fault_sim scenario: {scenario_id}")

    os.environ["F5_VPN_FAULT_SIM"] = "1"
    _RT.active = True
    _RT.scenario_id = scenario_id
    _RT.state = sc.build_state()
    _RT.findings.clear()
    _clear_component_cache()

    install_hooks(lambda: _RT.state if _RT.active else None)

    # Fresh diag context per activation — prevent cross-scenario bleed
    from app.diag_context import (
        clear_diag_context,
        set_access_path,
        set_internal_target,
        set_slow_scope,
        set_vpn_link_answer,
    )

    clear_diag_context()
    if sc.vpn_link_answer:
        set_vpn_link_answer(sc.vpn_link_answer)
    if sc.access_path:
        set_access_path(sc.access_path)
    if sc.slow_scope:
        set_slow_scope(sc.slow_scope)
    if sc.internal_target:
        set_internal_target(sc.internal_target, unknown=False)
    else:
        set_internal_target("", unknown=False)

    return sc


def reset_scenario_state() -> None:
    """Rebuild current scenario state (new diagnosis — no prior mock bleed)."""
    if not _RT.active or not _RT.scenario_id:
        return
    sc = get_scenario(_RT.scenario_id)
    if sc is None:
        return
    _RT.state = sc.build_state()
    _clear_component_cache()


def deactivate() -> None:
    uninstall_hooks()
    _RT.active = False
    _RT.scenario_id = ""
    _RT.state = None
    _clear_component_cache()
    os.environ.pop("F5_VPN_FAULT_SIM", None)
    try:
        from app.diag_context import clear_diag_context
        from app.user_info import clear_session_case_confirmed, clear_user_info_cache

        clear_diag_context()
        clear_session_case_confirmed()
        clear_user_info_cache()
    except Exception:  # noqa: BLE001
        pass


def record_finding(msg: str) -> None:
    _RT.findings.append(msg)


def mutation_was_blocked() -> bool:
    """True when no real mutating OS command slipped through."""
    bundle = get_hook_bundle()
    # Blocked list may contain attempted mutations — that is expected and safe.
    # Safety fails only if hooks are not installed while active.
    return bool(_RT.active and bundle.installed)
