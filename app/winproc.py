"""Silent Windows process helpers — no console / PowerShell flash."""

from __future__ import annotations

import subprocess
from typing import Sequence

# Prevent console window creation for child processes
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_STARTF_USESHOWWINDOW = getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
# Seconds to wait for output after a timed-out command was killed
_DRAIN_TIMEOUT = 5


def _startupinfo() -> subprocess.STARTUPINFO | None:
    if not hasattr(subprocess, "STARTUPINFO"):
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= _STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return si


def run_silent(
    cmd: Sequence[str],
    *,
    timeout: int | None = 30,
    cwd: str | None = None,
) -> subprocess.CompletedProcess[bytes]:
    # subprocess.run() waits without a limit for the output pipes after it kills a
    # timed-out command. A child of that command can keep the pipes open, so the
    # drain is limited here.
    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        creationflags=_CREATE_NO_WINDOW,
        startupinfo=_startupinfo(),
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        proc.kill()
        try:
            proc.communicate(timeout=_DRAIN_TIMEOUT)
        except subprocess.TimeoutExpired:
            pass
        raise
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def popen_silent(cmd: Sequence[str], *, cwd: str | None = None) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        list(cmd),
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
        startupinfo=_startupinfo(),
    )


def run_powershell_silent(script: str, *, timeout: int | None = 60) -> subprocess.CompletedProcess[bytes]:
    """Run PowerShell without a visible window (last resort — prefer non-PS tools)."""
    return run_silent(
        [
            "powershell.exe",
            "-NoProfile",
            "-NoLogo",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        timeout=timeout,
    )
