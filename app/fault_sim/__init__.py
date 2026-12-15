"""Development-only fault simulation environment (STEP 6-1).

Not part of customer builds. Activate only via scripts/run_fault_sim.py or
tests that call activate(). Real OS mutations are blocked while active.
"""

from __future__ import annotations

from app.fault_sim.runtime import (
    activate,
    deactivate,
    get_runtime,
    is_active,
    reset_scenario_state,
)

__all__ = [
    "activate",
    "deactivate",
    "get_runtime",
    "is_active",
    "reset_scenario_state",
]
