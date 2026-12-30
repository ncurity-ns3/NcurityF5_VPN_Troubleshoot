"""Resource / output path helpers.

User-facing results live on the real Windows Desktop (Known Folder API).
Internal workspaces live under %LOCALAPPDATA%\\F5_VPN_Troubleshoot\\.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """Resolve a path under resources/ (works for source and PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS) / "resources"
    else:
        base = app_root() / "resources"
    return base.joinpath(*parts)


def _known_folder_desktop() -> Path | None:
    """Resolve the real Desktop via Windows Known Folder API (OneDrive / redirection safe)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8),
            ]

        # FOLDERID_Desktop = {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
        desktop_id = GUID(
            0xB4BFCC3A,
            0xDB2C,
            0x424C,
            (wintypes.BYTE * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41),
        )
        SHGetKnownFolderPath = ctypes.windll.shell32.SHGetKnownFolderPath
        SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        SHGetKnownFolderPath.restype = ctypes.HRESULT
        path_ptr = ctypes.c_wchar_p()
        hr = SHGetKnownFolderPath(ctypes.byref(desktop_id), 0, None, ctypes.byref(path_ptr))
        if hr != 0 or not path_ptr.value:
            return None
        result = Path(path_ptr.value)
        try:
            ctypes.windll.ole32.CoTaskMemFree(path_ptr)
        except Exception:  # noqa: BLE001
            pass
        return result
    except Exception:  # noqa: BLE001
        return None


def desktop_dir() -> Path:
    """Actual Windows Desktop path (Known Folder). Do not pick by mere existence of candidates."""
    known = _known_folder_desktop()
    if known is not None:
        return known
    # Non-Windows / API failure fallback — USERPROFILE\\Desktop only (no existence shopping)
    return Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))


def _fault_sim_active() -> bool:
    return os.environ.get("F5_VPN_FAULT_SIM", "").strip() in ("1", "true", "TRUE", "yes", "YES")


def user_results_root() -> Path:
    """바탕화면/F5_VPN_Troubleshoot — user-visible results only.

    Fault-sim sessions write under LOCALAPPDATA/.../FaultSim/UserResults so
    customer Desktop results are never mixed with mock runs.
    """
    if _fault_sim_active():
        # appdata_root() already nests under FaultSim/
        path = appdata_root() / "UserResults"
        path.mkdir(parents=True, exist_ok=True)
        return path
    path = desktop_dir() / "F5_VPN_Troubleshoot"
    path.mkdir(parents=True, exist_ok=True)
    return path


def diagnosis_results_dir() -> Path:
    """바탕화면/F5_VPN_Troubleshoot/진단 결과"""
    path = user_results_root() / "진단 결과"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tool_results_dir() -> Path:
    """바탕화면/F5_VPN_Troubleshoot/개별 도구 결과"""
    path = user_results_root() / "개별 도구 결과"
    path.mkdir(parents=True, exist_ok=True)
    return path


def appdata_root() -> Path:
    """%LOCALAPPDATA%/F5_VPN_Troubleshoot — internal program workspace.

    When fault-sim is active, nest under FaultSim/ so backups, work, and logs
    never share paths with real user sessions.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or str(Path.home())
    path = Path(base) / "F5_VPN_Troubleshoot"
    if _fault_sim_active():
        path = path / "FaultSim"
    path.mkdir(parents=True, exist_ok=True)
    return path


def work_root() -> Path:
    path = appdata_root() / "Work"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backups_dir() -> Path:
    path = appdata_root() / "Backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tools_dir() -> Path:
    path = appdata_root() / "Tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = appdata_root() / "Logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def new_job_id() -> str:
    stamp = __import__("time").strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{uuid.uuid4().hex[:8]}"


def collection_dir() -> Path:
    """Where collectors write categorized outputs (01_System … 06_Recovery).

    Active collection session → Work/<job_id>/
    Standalone tool run → 개별 도구 결과/
    """
    try:
        from app.collect_session import is_session_active, session_work_dir

        if is_session_active():
            wd = session_work_dir()
            if wd is not None:
                wd.mkdir(parents=True, exist_ok=True)
                return wd
    except Exception:  # noqa: BLE001
        pass
    return tool_results_dir()


def troubleshoot_dir() -> Path:
    """Compatibility alias: collection output root (session work or tool results)."""
    return collection_dir()


def ensure_user_result_dirs() -> Path:
    """Create the user-facing folder tree and return its root."""
    root = user_results_root()
    diagnosis_results_dir()
    tool_results_dir()
    return root
