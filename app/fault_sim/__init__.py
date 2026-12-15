"""Development-only fault simulation environment (STEP 6-1).

Not part of customer builds. Activate only via scripts/run_fault_sim.py or
tests that call activate(). Real OS mutations are blocked while active.
"""

from __future__ import annotations

from app.fault_sim.runtime import (
    activate,
    deactivate,
    enable_process_guard,
    get_runtime,
    is_active,
    mutations_allowed,
    recovery_execution_allowed,
    reset_scenario_state,
    soft_deactivate,
    switch_scenario,
)

__all__ = [
    "activate",
    "deactivate",
    "enable_process_guard",
    "get_runtime",
    "is_active",
    "mutations_allowed",
    "recovery_execution_allowed",
    "reset_scenario_state",
    "soft_deactivate",
    "switch_scenario",
]
