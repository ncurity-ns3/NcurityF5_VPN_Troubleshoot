"""Timing records for recovery work, including the thread that ran it."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import datetime


def log_timing(name: str, phase: str, started: float | None = None) -> None:
    try:
        from app.diag_log import append_diag_event
    except Exception:  # noqa: BLE001
        return
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    thread = threading.current_thread()
    ui = "ui" if thread is threading.main_thread() else "worker"
    elapsed = ""
    if started is not None:
        elapsed = f" elapsed_ms={(time.perf_counter() - started) * 1000:.1f}"
    append_diag_event(
        f"timing {phase} op={name} at={now} thread={thread.name} "
        f"tid={threading.get_ident()} role={ui}{elapsed}"
    )


@contextmanager
def timed(name: str):
    started = time.perf_counter()
    log_timing(name, "start")
    try:
        yield
    finally:
        log_timing(name, "end", started)
