"""Background execution for recovery preparation and the recovery mutex owner."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

from app.ui_timing import log_timing, timed


class RecoveryLockOwner:
    """Hold the Windows mutex on one thread and release it on that same thread."""

    def __init__(self) -> None:
        from app.reboot_hold import RecoveryRunLock

        self.lock = RecoveryRunLock()
        self._acquired = threading.Event()
        self._release = threading.Event()
        self._released = threading.Event()
        self.acquired_ok = False
        self.acquire_thread = ""
        self.release_thread = ""
        self._thread = threading.Thread(target=self._run, name="recovery-lock", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wait_acquired(self, timeout: float | None = None) -> bool:
        self._acquired.wait(timeout)
        return self.acquired_ok

    def request_release(self) -> None:
        self._release.set()

    def _run(self) -> None:
        with timed("recovery_mutex_acquire"):
            self.acquire_thread = threading.current_thread().name
            try:
                self.acquired_ok = self.lock.acquire()
            except Exception:  # noqa: BLE001
                self.acquired_ok = False
        self._acquired.set()
        if not self.acquired_ok:
            self._released.set()
            return
        self._release.wait()
        with timed("recovery_mutex_release"):
            self.release_thread = threading.current_thread().name
            self.lock.release()
        log_timing(
            f"recovery_mutex_owner acquire_thread={self.acquire_thread} release_thread={self.release_thread}",
            "released",
        )
        self._released.set()


class BackgroundCall(QObject):
    finished = pyqtSignal(object)

    def __init__(self, fn: Callable[[], object]) -> None:
        super().__init__()
        self._fn = fn

    @pyqtSlot()
    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001
            result = exc
        self.finished.emit(result)


def start_background(owner: QObject, fn: Callable[[], object], done: Callable[[object], None]) -> tuple[QThread, BackgroundCall]:
    thread = QThread(owner)
    worker = BackgroundCall(fn)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(done)
    worker.finished.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    thread.start()
    return thread, worker
