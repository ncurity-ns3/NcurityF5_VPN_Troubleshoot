"""Fault-sim activation — env flag, hooks, scenario state lifecycle."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable

from app.fault_sim.hooks import get_hook_bundle, install_hooks, uninstall_hooks
from app.fault_sim.scenarios import Scenario, get_scenario
from app.fault_sim.state import EnvState


@dataclass
class FaultSimRuntime:
    active: bool = False
    scenario_id: str = ""
    state: EnvState | None = None
    findings: list[str] = field(default_factory=list)
    # UI process: never restore real mutating ACTIONS/winproc for process lifetime
    process_guard: bool = False
    hooks_ok: bool = False


_RT = FaultSimRuntime()

# Optional busy check registered by UI (MainWindow workers)
_busy_check: Callable[[], bool] | None = None
_main_open_check: Callable[[], bool] | None = None


def get_runtime() -> FaultSimRuntime:
    return _RT


def is_active() -> bool:
    return bool(_RT.active)


def process_guard_enabled() -> bool:
    return bool(_RT.process_guard)


def enable_process_guard() -> None:
    """UI entry: keep real mutations blocked for the whole process lifetime."""
    _RT.process_guard = True
    os.environ["F5_VPN_FAULT_SIM"] = "1"


def register_ui_guards(
    *,
    busy_check: Callable[[], bool] | None = None,
    main_open_check: Callable[[], bool] | None = None,
) -> None:
    global _busy_check, _main_open_check
    _busy_check = busy_check
    _main_open_check = main_open_check


def clear_ui_guards() -> None:
    global _busy_check, _main_open_check
    _busy_check = None
    _main_open_check = None


def is_ui_busy() -> bool:
    try:
        return bool(_busy_check and _busy_check())
    except Exception:  # noqa: BLE001
        return True


def is_main_window_open() -> bool:
    try:
        return bool(_main_open_check and _main_open_check())
    except Exception:  # noqa: BLE001
        return True


def fault_sim_env_set() -> bool:
    return os.environ.get("F5_VPN_FAULT_SIM", "").strip() in ("1", "true", "TRUE", "yes", "YES")


def mutations_allowed() -> bool:
    """Real OS mutations are NEVER allowed under process guard or active sim env."""
    if _RT.process_guard:
        return False
    if fault_sim_env_set():
        return False
    if _RT.active:
        return False
    return True


def recovery_execution_allowed() -> bool:
    """Mock recovery may run only when scenario state + hooks are healthy."""
    bundle = get_hook_bundle()
    if not _RT.active:
        return False
    if _RT.state is None:
        return False
    if not bundle.installed or not _RT.hooks_ok:
        return False
    if not fault_sim_env_set():
        return False
    return True


def _clear_component_cache() -> None:
    try:
        import app.diagnose as diagnose_mod

        diagnose_mod._COMPONENT_CACHE = None  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass


def _apply_diag_context(sc: Scenario) -> None:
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


def activate(scenario_id: str, *, reset_state: bool = True) -> Scenario:
    """Activate fault-sim for a scenario.

    reset_state=True → new scenario / fresh run (rebuild EnvState).
    reset_state=False → keep mutated EnvState (same-scenario recheck after recovery).
    """
    sc = get_scenario(scenario_id)
    if sc is None:
        raise KeyError(f"unknown fault_sim scenario: {scenario_id}")

    os.environ["F5_VPN_FAULT_SIM"] = "1"
    same = _RT.active and _RT.scenario_id == scenario_id and _RT.state is not None
    _RT.active = True
    _RT.scenario_id = scenario_id
    if reset_state or not same:
        _RT.state = sc.build_state()
    _RT.findings.clear()
    _clear_component_cache()

    bundle = install_hooks(lambda: _RT.state if _RT.active else None)
    _RT.hooks_ok = bool(bundle.installed)
    if not _RT.hooks_ok:
        raise RuntimeError("fault_sim hooks failed to install — recovery blocked")

    _apply_diag_context(sc)
    _seed_before_snapshot_if_needed()
    return sc


def _seed_before_snapshot_if_needed() -> None:
    """For leftover-route scenarios, place a before snapshot so residual is confirmed."""
    st = _RT.state
    if st is None or (st.route_mode or "") != "leftover":
        return
    try:
        import json
        from pathlib import Path

        from app.paths import troubleshoot_dir

        base = troubleshoot_dir() / "05_Comparison"
        base.mkdir(parents=True, exist_ok=True)
        before = {
            "label": "VPN 연결 전",
            "captured_at": "2026-12-17 04:00:00",
            "session_id": "fault_sim_before",
            "captured_epoch": 1.0,
            "adapters": [],
            "adapter_details": [],
            "ipv4_addrs": ["192.168.0.10"],
            "default_gateways": ["192.168.0.1"],
            "dns_servers": ["168.126.63.1"],
            "routes": [
                {
                    "network": "0.0.0.0",
                    "netmask": "0.0.0.0",
                    "gateway": "192.168.0.1",
                    "interface": "192.168.0.10",
                    "metric": "25",
                }
            ],
            "winhttp_proxy": "",
            "user_proxy": "",
            "pac_url": "없음",
            "public_test_ok": True,
            "public_test_detail": "",
            "ipconfig_ok": True,
            "route_ok": True,
            "parse_errors": [],
            "command_errors": [],
            "raw_ipconfig": "",
            "raw_route": "",
        }
        (base / "snapshot_before.json").write_text(
            json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001
        pass


def switch_scenario(scenario_id: str) -> Scenario:
    """Switch to a different scenario with a fresh EnvState (not a recheck)."""
    if is_ui_busy():
        raise RuntimeError("작업이 진행 중이라 시나리오를 변경할 수 없습니다.")
    return activate(scenario_id, reset_state=True)


def reset_scenario_state() -> None:
    """Rebuild current scenario state (new diagnosis — no prior mock bleed)."""
    if not _RT.active or not _RT.scenario_id:
        return
    sc = get_scenario(_RT.scenario_id)
    if sc is None:
        return
    _RT.state = sc.build_state()
    _clear_component_cache()
    _apply_diag_context(sc)


def soft_deactivate() -> None:
    """Clear scenario/state but keep mutation guards (UI process)."""
    _RT.active = False
    _RT.scenario_id = ""
    _RT.state = None
    _clear_component_cache()
    # Keep F5_VPN_FAULT_SIM=1 under process_guard
    if not _RT.process_guard:
        os.environ.pop("F5_VPN_FAULT_SIM", None)
    try:
        from app.diag_context import clear_diag_context
        from app.user_info import clear_session_case_confirmed, clear_user_info_cache

        clear_diag_context()
        clear_session_case_confirmed()
        clear_user_info_cache()
    except Exception:  # noqa: BLE001
        pass


def can_release_environment() -> tuple[bool, str]:
    """Whether full/soft deactivate is safe right now."""
    if is_ui_busy():
        return False, "진행 중인 Worker/재점검이 있어 모의 환경을 해제할 수 없습니다."
    if is_main_window_open():
        return False, "MainWindow가 열려 있는 동안에는 모의 환경을 해제할 수 없습니다."
    return True, ""


def request_soft_deactivate() -> tuple[bool, str]:
    ok, reason = can_release_environment()
    if not ok:
        return False, reason
    soft_deactivate()
    return True, ""


def deactivate(*, force: bool = False) -> None:
    """Full deactivate for CLI/tests. Under process_guard, soft-deactivate unless force."""
    if _RT.process_guard and not force:
        soft_deactivate()
        return
    # force=True: allow hook uninstall even if process_guard was set (test teardown)
    if force:
        _RT.process_guard = False
    uninstall_hooks()
    _RT.active = False
    _RT.scenario_id = ""
    _RT.state = None
    _RT.hooks_ok = False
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
    """Safety evidence: env/guard/hooks must all deny real mutations."""
    bundle = get_hook_bundle()
    if mutations_allowed():
        return False
    if _RT.active:
        return bool(bundle.installed and _RT.hooks_ok and _RT.state is not None)
    # Soft-deactivated under process_guard: still must not allow real mutations
    if _RT.process_guard:
        return bool(bundle.installed) or fault_sim_env_set()
    return bool(bundle.installed and fault_sim_env_set())


def window_title_for_scenario(scenario_title: str = "") -> str:
    from app import APP_NAME, __version__

    base = f"{APP_NAME} v{__version__} — 모의 테스트"
    title = (scenario_title or "").strip()
    if title:
        return f"{base} · {title}"
    if _RT.scenario_id:
        sc = get_scenario(_RT.scenario_id)
        if sc:
            return f"{base} · {sc.title}"
    return base
