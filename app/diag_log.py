"""Permanent diagnosis event log for crash / hang investigation.

Append-only under %LOCALAPPDATA%/F5_VPN_Troubleshoot/Logs.
Does not replace the user-facing support pack.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
import traceback
from pathlib import Path

_FAULT_ENABLED = False
_FAULT_FILE = None


def _log_path() -> Path:
    from app.paths import logs_dir

    return logs_dir() / "diagnosis_events.log"


def append_diag_event(message: str) -> None:
    """Best-effort append; never raises to callers."""
    try:
        from app.user_info import redact_sensitive_text

        path = _log_path()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} [{threading.current_thread().name}] {redact_sensitive_text(message)}\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:  # noqa: BLE001
        pass


def enable_fault_handler() -> None:
    """Enable faulthandler to diagnosis_fault.log (native crash breadcrumbs)."""
    global _FAULT_ENABLED, _FAULT_FILE
    if _FAULT_ENABLED:
        return
    try:
        from app.paths import logs_dir

        path = logs_dir() / "diagnosis_fault.log"
        _FAULT_FILE = path.open("a", encoding="utf-8")
        # Windows also reports harmless exceptions here, such as 0x8001010D while a screen
        # reader is open. Reading the stacks of running threads at that moment can crash.
        faulthandler.enable(file=_FAULT_FILE, all_threads=False)
        _FAULT_ENABLED = True
        append_diag_event("faulthandler_enabled")
    except Exception as exc:  # noqa: BLE001
        append_diag_event(f"faulthandler_failed err={exc!r}")


def install_excepthook() -> None:
    """Log uncaught Python exceptions without replacing a prior hook's behavior."""
    previous = sys.excepthook

    def _hook(exc_type, exc, tb) -> None:  # noqa: ANN001
        try:
            text = "".join(traceback.format_exception(exc_type, exc, tb))
            append_diag_event(f"uncaught_exception\n{text}")
        except Exception:  # noqa: BLE001
            pass
        previous(exc_type, exc, tb)

    sys.excepthook = _hook
    append_diag_event("excepthook_installed")
