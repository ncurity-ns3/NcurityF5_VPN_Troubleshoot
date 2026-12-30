"""Base class for tests that create Qt widgets."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WAIT_MS = 30_000
_application = None


def application():
    """The one QApplication of this process, kept alive until the process ends."""
    global _application  # noqa: PLW0603
    from PyQt6.QtWidgets import QApplication

    if _application is None:
        _application = QApplication.instance() or QApplication([])
    return _application


def dispose_windows() -> list[str]:
    """Stop the threads of every open window and destroy it. Returns what could not be stopped."""
    from PyQt6 import sip

    from app.qt_shutdown import release_window

    app = application()
    left = []
    for widget in app.topLevelWidgets():
        # A dialog or popup with a parent is destroyed together with its parent.
        if sip.isdeleted(widget) or widget.parent() is not None:
            continue
        name = type(widget).__name__
        if not release_window(app, widget, WAIT_MS):
            left.append(name)
    return left


class QtTestCase(unittest.TestCase):
    """Destroys the windows of each test before the next one starts.

    A closed window is not destroyed, so without this it stays until garbage
    collection, possibly with a running thread, and Qt then aborts the process.
    """

    def run(self, result=None):
        application()
        return super().run(result)

    def doCleanups(self):  # noqa: N802
        # Cleanups run last-in first-out, so windows go before patches are removed.
        self.addCleanup(self._dispose_windows)
        return super().doCleanups()

    def _dispose_windows(self) -> None:
        left = dispose_windows()
        self.assertEqual(left, [], "작업 스레드가 끝나지 않은 창이 남았습니다")
