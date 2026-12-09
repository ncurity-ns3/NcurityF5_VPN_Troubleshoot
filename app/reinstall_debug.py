"""Immediate-flush file log for reinstall freeze diagnosis.

Writes to Desktop\\F5_VPN_Troubleshoot\\reinstall_debug.log so hangs before
Worker/UI logs still leave a trail.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()


def debug_log_path() -> Path:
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
