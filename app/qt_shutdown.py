"""Stop a window's background work, then destroy the window.

Qt aborts the process when a QThread object is destroyed while its thread is
still running. A window must therefore never be left to garbage collection or
interpreter shutdown with a live thread.
"""

from __future__ import annotations


def stop_background_work(win, wait_ms: int | None = None) -> bool:
    """Ask every worker to stop and wait for it. True when nothing is running.

    A step in progress is never killed: ending the process halfway through a
    recovery could leave the PC half changed. Without wait_ms there is no time
    limit here; the external commands in each step have their own timeouts.
    """
    from PyQt6.QtCore import QThread

    for name in ("_worker", "_diag_worker", "_pack_worker", "_admin_worker"):
        worker = getattr(win, name, None)
        if worker is not None:
            worker.request_cancel()

    stopped = True
    for thread in win.findChildren(QThread):
        # The queued quit() from a worker is not delivered once the event loop ended.
        thread.quit()
        finished = thread.wait() if wait_ms is None else thread.wait(wait_ms)
        stopped = stopped and finished

    hold = getattr(win, "_startup_hold_worker_thread", None)
    if hold is not None:
        hold.join(None if wait_ms is None else wait_ms / 1000)
        stopped = stopped and not hold.is_alive()
    return stopped


def release_window(app, win, wait_ms: int | None = None) -> bool:
    """Destroy the window while QApplication is alive. False when work is still running."""
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent

    if win is None or sip.isdeleted(win):
        return True
    if not stop_background_work(win, wait_ms):
        return False
    release_lock = getattr(win, "_release_recovery_run_lock", None)
    if release_lock is not None:
        release_lock()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    if not sip.isdeleted(win):
        sip.delete(win)
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return True
