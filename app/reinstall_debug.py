"""Immediate-flush file log for reinstall freeze diagnosis.

Writes to Desktop\\F5_VPN_Troubleshoot\\reinstall_debug.log during normal user runs,
and separates development/unit-test logs into TEMP so unit tests never pollute user logs.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()


def _is_test_runtime() -> bool:
    if os.environ.get("F5_VPN_TEST_MODE") == "1":
        return True
    return "unittest" in sys.modules or "pytest" in sys.modules


def debug_log_path() -> Path:
    if _is_test_runtime():
        d = Path(tempfile.gettempdir()) / "F5_VPN_Troubleshoot_DevTests"
        d.mkdir(parents=True, exist_ok=True)
        return d / "reinstall_debug_test.log"

    from app.paths import troubleshoot_dir

    return troubleshoot_dir() / "reinstall_debug.log"


def dbg(phase: str, detail: str = "") -> None:
    """Append one line and flush immediately (safe from GUI or worker thread)."""
    try:
        path = debug_log_path()
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        tid = threading.get_ident()
        line = f"{ts} | tid={tid} | {phase}"
        if detail:
            line = f"{line} | {detail}"
        line += "\n"
        with _lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
    except Exception:  # noqa: BLE001
        # Never break reinstall because of debug logging.
        pass
