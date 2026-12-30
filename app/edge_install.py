"""Edge Client install/remove presence checks and external installer discovery."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import threading
import time
import winreg
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.health import (
    COMPONENT_EXES,
    F5_VPN_CLIENT,
    LEGACY_EDGE_DIR,
    _service_info,
    _uninstall_entries,
)
from app.paths import app_root, resource_path, troubleshoot_dir
from app.winproc import run_powershell_silent, run_silent

LogFn = Callable[[str], None]

# Processes belonging to Edge Client itself (not unrelated F5 products).
EDGE_CLIENT_PROCESSES = (
    "f5fpclientW.exe",
    "f5fpclient.exe",
    "f5wininfo.exe",
)

# Windows Installer transaction mutex (Global namespace on Vista+).
_MSI_EXECUTE_MUTEX_NAMES = (
    r"Global\_MSIExecute",
    r"_MSIExecute",
)

# probe_msi / _msiexec_busy states
MSI_STATE_BUSY = "busy"
MSI_STATE_IDLE = "idle"
MSI_STATE_UNKNOWN = "unknown"

INSTALL_OUTCOME_LAUNCH_FAILED = "launch_failed"
INSTALL_OUTCOME_IN_PROGRESS = "in_progress"
INSTALL_OUTCOME_CANCELLED = "cancelled"
INSTALL_OUTCOME_FAILED = "failed"
INSTALL_OUTCOME_REBOOT_REQUIRED = "reboot_required"
INSTALL_OUTCOME_INSTALLED = "installed"
INSTALL_OUTCOME_UNKNOWN = "unknown"

# Required after a typical BIG-IP Edge Client package install (f5wininfo categories).
REQUIRED_COMPONENT_CHECKS: list[tuple[str, str]] = [
    ("BIG-IP Edge Client", "edge_client"),
    ("Network Access", "network_access"),
    ("Application Tunnels", "application_tunnels"),
    ("Component Installer", "component_installer"),
]

# Optional — missing is noted, not an automatic failure.
OPTIONAL_COMPONENT_CHECKS: list[tuple[str, str]] = [
    ("Endpoint Security", "endpoint_security"),
    ("Windows Logon Integration", "windows_logon"),
    ("Traffic Control", "traffic_control"),
    ("DNS Relay Proxy", "dns_relay"),
    ("BIG-IP Edge Client COM API", "com_api"),
    ("Base Controls", "base_controls"),
]

_job_lock = threading.Lock()
_job_active: str | None = None


@dataclass
class PresenceInfo:
    modern_client: bool = False
    legacy_dir: bool = False
    uninstall_entries: list[tuple[str, str]] = field(default_factory=list)
    running_processes: list[str] = field(default_factory=list)
    display_version: str = ""
    component_exes_present: list[str] = field(default_factory=list)
    component_installer: str = ""  # MISSING|STOPPED|RUNNING|...
    traffic_srv: str = ""
    prelogon: str = ""

    @property
    def has_main_reg(self) -> bool:
        return any(e[0].strip().lower() == "big-ip edge client" for e in self.uninstall_entries)

    @property
    def installed(self) -> bool:
        return self.modern_client or self.legacy_dir or self.has_main_reg

    @property
    def removed_core(self) -> bool:
        """Client binary/reg gone — not sufficient alone for clean remove."""
        return (not self.modern_client) and (not self.legacy_dir) and (not self.has_main_reg)

    @property
    def removed(self) -> bool:
        """Backward-compatible alias for removed_core."""
        return self.removed_core

    @property
    def clean_removed(self) -> bool:
        """Clean remove: Edge Client traces and Edge-bundled components are gone."""
        if not self.removed_core:
            return False
        if self.component_exes_present:
            return False
        if self.component_installer and self.component_installer != "MISSING":
            return False
        if self.running_processes:
            return False
        return True


@dataclass
class VerifyResult:
    ok: bool
    path: Path | None = None
    reason: str = ""
    details: list[str] = field(default_factory=list)


@dataclass
class InstallOutcome:
    status: str
    message: str = ""
    returncode: int | None = None
    path: Path | None = None

    @property
    def success(self) -> bool:
        return self.status in (
            INSTALL_OUTCOME_INSTALLED,
            INSTALL_OUTCOME_REBOOT_REQUIRED,
        )


@dataclass
class ComponentCheckResult:
    name: str
    key: str
    required: bool
    present: bool
    detail: str = ""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log(log: LogFn | None, msg: str) -> None:
    if log:
        log(msg)


def log_step(log: LogFn | None, phase: str, detail: str = "") -> float:
    """Log a timestamped phase marker; returns monotonic start for duration pairing."""
    msg = f"[{_now()}] {phase}"
    if detail:
        msg = f"{msg} — {detail}"
    _log(log, msg)
    return time.monotonic()


def log_step_done(log: LogFn | None, phase: str, started: float, detail: str = "") -> None:
    elapsed = max(0.0, time.monotonic() - started)
    msg = f"[{_now()}] {phase} 완료 ({elapsed:.1f}s)"
    if detail:
        msg = f"{msg} — {detail}"
    _log(log, msg)


def try_begin_job(name: str) -> tuple[bool, str]:
    global _job_active
    with _job_lock:
        if _job_active:
            return False, f"이미 '{_job_active}' 작업이 진행 중입니다. 중복 실행할 수 없습니다."
        _job_active = name
        return True, ""


def end_job(name: str) -> None:
    global _job_active
    with _job_lock:
        if _job_active == name:
            _job_active = None


def _process_running(image: str) -> bool:
    try:
        r = run_silent(["tasklist", "/FI", f"IMAGENAME eq {image}"], timeout=10)
        text = (r.stdout or b"").decode("cp949", errors="replace")
        low = text.lower()
        if not text.strip():
            return False
        if "no tasks" in low or "실행 중인 작업이 없습니다" in text:
            return False
        return image.lower() in low
    except Exception:  # noqa: BLE001
        return False


def _installer_inprogress_key_present() -> tuple[str, str]:
    """Registry hint: Installer\\InProgress means a transaction is active."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\InProgress",
        ):
            return MSI_STATE_BUSY, "Installer\\InProgress 키 존재"
    except FileNotFoundError:
        return MSI_STATE_IDLE, "InProgress 키 없음"
    except OSError as exc:
        return MSI_STATE_UNKNOWN, f"InProgress 키 확인 실패: {exc}"


def _msi_execute_mutex_state() -> tuple[str, str]:
    """Detect active MSI via OpenMutex on _MSIExecute (no WMIC).

    Open only — never create the mutex — so we do not accidentally own/hold it.
    Handles are always closed when OpenMutex succeeds.
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    OpenMutexW = kernel32.OpenMutexW
    OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    OpenMutexW.restype = wintypes.HANDLE
    CloseHandle = kernel32.CloseHandle
    GetLastError = kernel32.GetLastError
    SetLastError = kernel32.SetLastError

    SYNCHRONIZE = 0x00100000
    ERROR_FILE_NOT_FOUND = 2
    ERROR_ACCESS_DENIED = 5

    saw_not_found = False
    last_err = 0
    last_name = ""
    for name in _MSI_EXECUTE_MUTEX_NAMES:
        last_name = name
        SetLastError(0)
        handle = OpenMutexW(SYNCHRONIZE, False, name)
        if handle:
            # Mutex exists → an installer transaction holds it.
            CloseHandle(handle)
            return MSI_STATE_BUSY, f"MSI mutex 활성 ({name})"
        last_err = int(GetLastError() or 0)
        if last_err == ERROR_FILE_NOT_FOUND:
            saw_not_found = True
            continue
        if last_err == ERROR_ACCESS_DENIED:
            # Object exists but this process cannot open it — treat as busy.
            return MSI_STATE_BUSY, f"MSI mutex 접근 거부(진행 중으로 판단) ({name})"
        return MSI_STATE_UNKNOWN, f"MSI mutex 확인 실패 ({name}) err={last_err}"

    if saw_not_found:
        return MSI_STATE_IDLE, "MSI mutex 없음 (_MSIExecute)"
    return MSI_STATE_UNKNOWN, f"MSI mutex 확인 실패 ({last_name}) err={last_err}"


def _msiexec_busy() -> tuple[str, str]:
    """Return (state, detail) for Windows Installer: busy | idle | unknown.

    Does not use WMIC. Does not treat msiexec.exe process presence as busy.
    Never force-kills msiexec.
    """
    # 1) Transaction mutex (authoritative when available)
    mutex_state, mutex_detail = _msi_execute_mutex_state()
    if mutex_state == MSI_STATE_BUSY:
        return MSI_STATE_BUSY, mutex_detail
    if mutex_state == MSI_STATE_UNKNOWN:
        # Mutex probe failed — do not invent busy/idle from msiexec.exe alone.
        return MSI_STATE_UNKNOWN, mutex_detail

    # 2) Optional registry corroboration (idle mutex + InProgress => still busy)
    key_state, key_detail = _installer_inprogress_key_present()
    if key_state == MSI_STATE_BUSY:
        return MSI_STATE_BUSY, key_detail
    if key_state == MSI_STATE_UNKNOWN:
        # Mutex said idle; registry unknown — prefer idle with a note.
        return MSI_STATE_IDLE, f"{mutex_detail}; {key_detail}"

    return MSI_STATE_IDLE, mutex_detail


def wait_windows_installer_idle(
    log: LogFn | None = None,
    *,
    timeout_sec: int = 900,
    poll_sec: float = 2.0,
    max_unknown_streak: int = 3,
) -> tuple[bool, str]:
    """Wait until Windows Installer is idle. Does not force-kill msiexec.

    - busy: keep waiting (until timeout)
    - idle: require two consecutive idle samples
    - unknown: do not spin for full timeout; fail after max_unknown_streak
    """
    t0 = log_step(log, "Windows Installer 작업 종료 대기")
    started = time.monotonic()
    last = ""
    unknown_streak = 0
    while time.monotonic() - started < timeout_sec:
        state, detail = _msiexec_busy()
        if detail != last:
            _log(log, f"  [{_now()}] Installer 상태: {state} — {detail}")
            last = detail

        if state == MSI_STATE_UNKNOWN:
            unknown_streak += 1
            _log(
                log,
                f"  Installer 상태 확인 실패 ({unknown_streak}/{max_unknown_streak}): {detail}",
            )
            if unknown_streak >= max_unknown_streak:
                msg = (
                    f"Windows Installer 상태 확인 반복 실패 — {detail}. "
                    "msiexec 프로세스 존재만으로 대기하지 않습니다. "
                    "다른 설치가 진행 중이면(오류 1618) 종료 후 다시 시도하세요."
                )
                _log(log, f"[{_now()}] {msg}")
                return False, msg
            time.sleep(poll_sec)
            continue

        unknown_streak = 0
        if state == MSI_STATE_IDLE:
            # Require two consecutive idle samples to avoid racing nested MSI.
            time.sleep(poll_sec)
            state2, detail2 = _msiexec_busy()
            if state2 == MSI_STATE_IDLE:
                msg = f"Windows Installer 유휴 확인 ({detail2})"
                log_step_done(log, "Windows Installer 작업 종료 대기", t0, msg)
                return True, msg
            if state2 == MSI_STATE_UNKNOWN:
                unknown_streak = 1
                last = detail2
                _log(log, f"  [{_now()}] Installer 상태: unknown — {detail2}")
            else:
                last = detail2
            time.sleep(poll_sec)
            continue

        # busy
        elapsed = int(time.monotonic() - started)
        if elapsed > 0 and elapsed % 15 == 0:
            _log(log, f"  삭제/설치 MSI 대기 중… {elapsed}초 — {detail}")
        time.sleep(poll_sec)

    msg = (
        f"Windows Installer 유휴 대기 시간 초과 ({timeout_sec}s) — 마지막: {last}. "
        "오류 1618(Another installation is in progress)이 나면 "
        "다른 설치/업데이트 종료 후 다시 시도하세요."
    )
    _log(log, f"[{_now()}] {msg}")
    return False, msg


def wait_process_exit(
    proc,
    log: LogFn | None = None,
    *,
    label: str,
    timeout_sec: int = 900,
) -> tuple[bool, int | None]:
    """Wait for a Popen process to exit. Returns (ok, returncode)."""
    t0 = log_step(log, f"{label} 프로세스 종료 대기", f"pid={getattr(proc, 'pid', '?')}")
    started = time.monotonic()
    last_ping = 0.0
    while time.monotonic() - started < timeout_sec:
        code = proc.poll()
        if code is not None:
            log_step_done(
                log,
                f"{label} 프로세스 종료 대기",
                t0,
                f"exit={code}",
            )
            return True, code
        now = time.monotonic()
        if now - last_ping >= 15:
            _log(log, f"  [{_now()}] {label} 진행 중… {int(now - started)}초 (pid={proc.pid})")
            last_ping = now
        time.sleep(1.0)
    _log(log, f"[{_now()}] {label} 프로세스 종료 대기 시간 초과")
    return False, None


# Path markers used only to classify PendingFileRenameOperations (never edit the key).
_F5_PENDING_MARKERS = (
    "f5",
    "big-ip",
    "bigip",
    "edge client",
    "f5 networks",
    "f5 vpn",
    "f5vpn",
    "tunnelserver",
    "f5fpclient",
    "f5wininfo",
    "f5trafficsrv",
    "f5prelogon",
)


def _normalize_multi_sz(val: object) -> list[str]:
    """Normalize REG_MULTI_SZ / MULTI_SZ-like values to a list of strings."""
    if val is None:
        return []
    if isinstance(val, (list, tuple)):
        out: list[str] = []
        for item in val:
            if item is None:
                continue
            s = item.decode("utf-16-le", errors="replace") if isinstance(item, bytes) else str(item)
            if s:
                out.append(s)
        return out
    if isinstance(val, bytes):
        try:
            text = val.decode("utf-16-le", errors="replace")
        except Exception:  # noqa: BLE001
            text = val.decode("utf-8", errors="replace")
        return [p for p in text.split("\x00") if p]
    if isinstance(val, str):
        return [p for p in val.split("\x00") if p]
    return [str(val)] if str(val) else []


def _pending_rename_pairs(entries: list[str]) -> list[tuple[str, str]]:
    """PendingFileRenameOperations is src/dst pairs (empty dst = delete on reboot)."""
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(entries):
        src = entries[i]
        dst = entries[i + 1] if i + 1 < len(entries) else ""
        # Registry often stores blank placeholders between pairs.
        if src:
            pairs.append((src, dst))
        i += 2
    return pairs


def _is_f5_related_path(path: str) -> bool:
    low = path.replace("/", "\\").lower()
    return any(m in low for m in _F5_PENDING_MARKERS)


def read_pending_file_rename_operations() -> list[tuple[str, str]]:
    """Read PendingFileRenameOperations pairs. Does not modify the registry."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager",
        ) as key:
            try:
                val, _ = winreg.QueryValueEx(key, "PendingFileRenameOperations")
            except FileNotFoundError:
                return []
            except OSError:
                return []
        return _pending_rename_pairs(_normalize_multi_sz(val))
    except OSError:
        return []


def assess_reinstall_reboot(log: LogFn | None = None) -> tuple[bool, str]:
    """Decide whether reboot registry hints should **block** a new Edge install.

    PendingFileRenameOperations / Windows Update / CBS hints are logged.
    Non-F5 entries are informational only.
    F5-related pending renames are also non-blocking after a verified clean remove
    (installer itself may still request reboot via exit 3010/1641).

    Returns (blocks_install, summary). Does not delete or edit registry values.
    """
    notes: list[str] = []
    f5_pairs: list[tuple[str, str]] = []
    other_pairs: list[tuple[str, str]] = []

    pairs = read_pending_file_rename_operations()
    if pairs:
        _log(log, f"  PendingFileRenameOperations: {len(pairs)}건 확인 (레지스트리 변경 없음)")
        for src, dst in pairs:
            op = "삭제 예약" if not (dst or "").strip() else f"이름 변경 → {dst}"
            line = f"{src} ({op})"
            if _is_f5_related_path(src) or _is_f5_related_path(dst or ""):
                f5_pairs.append((src, dst))
                _log(log, f"  · [F5 관련] {line}")
            else:
                other_pairs.append((src, dst))
                _log(log, f"  · [참고/비F5] {line}")
        if other_pairs:
            notes.append(f"비F5 PendingFileRename {len(other_pairs)}건(참고)")
        if f5_pairs:
            notes.append(
                f"F5 관련 PendingFileRename {len(f5_pairs)}건"
                "(클린 삭제·MSI 유휴 확인 후에는 설치 차단하지 않음)"
            )
    else:
        _log(log, "  PendingFileRenameOperations: 없음 또는 비어 있음")

    wu = False
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
        ):
            wu = True
    except OSError:
        pass
    if wu:
        notes.append("WindowsUpdate\\RebootRequired(참고)")
        _log(log, "  Windows Update 재부팅 표시 있음 — 설치 필수 차단 사유로 쓰지 않음")

    cbs = False
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
        ):
            cbs = True
    except OSError:
        pass
    if cbs:
        notes.append("CBS\\RebootPending(참고)")
        _log(log, "  CBS 재부팅 표시 있음 — 설치 필수 차단 사유로 쓰지 않음")

    summary = "; ".join(notes) if notes else ""
    # Presence of reboot hints alone must not block reinstall after clean remove.
    blocks_install = False
    return blocks_install, summary


def reboot_pending() -> tuple[bool, str]:
    """Compatibility wrapper.

    Historical callers treated a True result as "must stop reinstall". That caused
    false blocks on unrelated PendingFileRenameOperations. This now returns
    ``assess_reinstall_reboot()``: ``True`` only when install must be blocked
    (currently never for PFRO/WU/CBS alone).
    """
    return assess_reinstall_reboot(None)


def probe_edge_presence() -> PresenceInfo:
    entries = _uninstall_entries()
    edge_main = next((e for e in entries if e[0].strip().lower() == "big-ip edge client"), None)
    edge_entries = [
        e
        for e in entries
        if "edge client" in e[0].lower() or "big-ip edge" in e[0].lower()
    ]
    running = [name for name in EDGE_CLIENT_PROCESSES if _process_running(name)]
    comps = [p.name for p in COMPONENT_EXES if p.exists()]
    ci, _ = _service_info("F5 Networks Component Installer")
    traffic, _ = _service_info("F5TrafficSrv")
    prelogon, _ = _service_info("F5PrelogonHelperService64")
    return PresenceInfo(
        modern_client=F5_VPN_CLIENT.exists(),
        legacy_dir=LEGACY_EDGE_DIR.exists(),
        uninstall_entries=edge_entries,
        running_processes=running,
        display_version=(edge_main[1] if edge_main else ""),
        component_exes_present=comps,
        component_installer=ci,
        traffic_srv=traffic,
        prelogon=prelogon,
    )


def presence_summary(info: PresenceInfo) -> str:
    bits = [
        f"현대 클라이언트={'있음' if info.modern_client else '없음'}",
        f"레거시 폴더={'있음' if info.legacy_dir else '없음'}",
        f"등록={len(info.uninstall_entries)}건",
        f"구성EXE={','.join(info.component_exes_present) or '없음'}",
        f"ComponentInstaller={info.component_installer or '?'}",
        f"프로세스={','.join(info.running_processes) or '없음'}",
    ]
    if info.display_version:
        bits.append(f"버전={info.display_version}")
    return " · ".join(bits)


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def _is_same_or_nested(a: Path, b: Path) -> bool:
    """True if resolved paths are equal or either is inside the other."""
    ra, rb = _resolved(a), _resolved(b)
    if ra is None or rb is None:
        return True
    if ra == rb:
        return True
    try:
        ra.relative_to(rb)
        return True
    except ValueError:
        pass
    try:
        rb.relative_to(ra)
        return True
    except ValueError:
        pass
    return False


def _is_link_or_junction(path: Path) -> bool:
    """Skip symlinks / Windows junctions to avoid cyclic copy trees."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
    except OSError:
        return True
    return False


def _should_skip_backup_name(name: str) -> bool:
    low = name.lower()
    if low.startswith("pre_remove_logs_"):
        return True
    if low == "backups":
        return True
    return False


def _backup_copy_ignore(dest_root: Path):
    """Ignore previous backups, the destination tree, and reparse points."""

    def _ignore(directory: str, names: list[str]) -> set[str]:
        skipped: set[str] = set()
        base = Path(directory)
        for name in names:
            if _should_skip_backup_name(name):
                skipped.add(name)
                continue
            child = base / name
            if _is_link_or_junction(child):
                skipped.add(name)
                continue
            if _is_same_or_nested(child, dest_root):
                skipped.add(name)
                continue
        return skipped

    return _ignore


def preserve_logs_before_remove(log: LogFn | None = None) -> Path | None:
    """Copy existing F5-related logs aside before /r wipe (best-effort).

    Backup root is outside ``03_F5`` (``Backups/pre_remove_logs_*``) so copying
    troubleshoot logs cannot recurse into the destination. Failures are logged
    and must not abort the subsequent remove.
    """
    import traceback

    from app.reinstall_debug import dbg

    t0 = log_step(log, "삭제 전 로그 보존")
    # Unique stamp for back-to-back calls (second + monotonic counter).
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{time.time_ns() % 1_000_000_000:09d}"
    # Keep backups in LOCALAPPDATA Backups/ — never under user Desktop results.
    from app.paths import backups_dir

    dest = backups_dir() / f"pre_remove_logs_{stamp}"
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _log(log, f"  보존 폴더 생성 실패: {exc}")
        dbg("preserve_logs_mkdir_fail", str(exc))
        log_step_done(log, "삭제 전 로그 보존", t0, "폴더 생성 실패(삭제 계속)")
        return None

    # Distinct subdirs: LOCALAPPDATA and PROGRAMDATA both use "F5 Networks".
    sources: list[tuple[Path, str]] = [
        (
            Path(os.environ.get("LOCALAPPDATA", "")) / "F5 Networks",
            "LocalAppData_F5_Networks",
        ),
        (
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "F5 Networks",
            "ProgramData_F5_Networks",
        ),
        (troubleshoot_dir() / "03_F5", "Troubleshoot_03_F5"),
    ]

    copied = 0
    try:
        dest_res = dest.resolve()
    except OSError as exc:
        _log(log, f"  보존 경로 resolve 실패: {exc}")
        dbg("preserve_logs_resolve_fail", str(exc))
        log_step_done(log, "삭제 전 로그 보존", t0, "경로 확인 실패(삭제 계속)")
        return None

    for src, sub_name in sources:
        if not src.exists():
            continue
        target = dest / sub_name
        try:
            src_res = _resolved(src)
            if src_res is None:
                _log(log, f"  보존 건너뜀(경로 확인 실패): {src}")
                continue
            # Never copy a tree that contains (or is) the destination.
            if _is_same_or_nested(src, dest_res):
                _log(log, f"  보존 건너뜀(대상과 중첩): {src}")
                continue
            if src.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                copied += 1
                continue
            if _is_link_or_junction(src):
                _log(log, f"  보존 건너뜀(링크/정션): {src}")
                continue
            shutil.copytree(
                src,
                target,
                dirs_exist_ok=True,
                symlinks=False,
                ignore_dangling_symlinks=True,
                ignore=_backup_copy_ignore(dest_res),
            )
            copied += 1
        except Exception as exc:  # noqa: BLE001
            _log(log, f"  보존 실패 {src}: {exc}")
            dbg(
                "preserve_logs_copy_fail",
                f"src={src} err={exc}\n{traceback.format_exc()}",
            )

    log_step_done(log, "삭제 전 로그 보존", t0, f"{copied}개 경로 → {dest}")
    dbg("preserve_logs_done", f"copied={copied} dest={dest}")
    return dest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _authenticode(path: Path) -> tuple[str, str, str, str]:
    """Return (status, subject, message, chain). Chain is used to relate a trust error to Sectigo."""
    escaped = str(path).replace("'", "''")
    ps = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{escaped}'; "
        "$chain = ''; "
        "try { "
        "if ($s.SignerCertificate) { "
        "$c = New-Object System.Security.Cryptography.X509Certificates.X509Chain; "
        "$c.ChainPolicy.RevocationMode = 'NoCheck'; "
        "[void]$c.Build($s.SignerCertificate); "
        "$chain = ($c.ChainElements | ForEach-Object { $_.Certificate.Subject }) -join ' ;; ' "
        "} "
        "} catch { } "
        "$f = @($s.Status.ToString(), [string]$s.SignerCertificate.Subject, "
        "[string]$s.StatusMessage, $chain) | ForEach-Object { $_ -replace '[|\\r\\n]', ' ' }; "
        "Write-Output ($f -join '|')"
    )
    try:
        r = run_powershell_silent(ps, timeout=30)
        out = (r.stdout or b"").decode("utf-8", errors="replace") + (
            r.stderr or b""
        ).decode("utf-8", errors="replace")
        line = out.strip().splitlines()[-1] if out.strip() else ""
        parts = line.split("|")
        return (
            parts[0] if parts else "",
            parts[1] if len(parts) > 1 else "",
            parts[2] if len(parts) > 2 else "",
            parts[3] if len(parts) > 3 else "",
        )
    except Exception as exc:  # noqa: BLE001
        return "", "", str(exc), ""


@dataclass
class InstallerCandidate:
    path: Path
    size: int = 0
    mtime: float = 0.0
    version: str = ""

    @property
    def display_size(self) -> str:
        n = float(self.size)
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024.0 or unit == "GB":
                if unit == "B":
                    return f"{int(n)} {unit}"
                return f"{n:.1f} {unit}"
            n /= 1024.0
        return f"{self.size} B"

    @property
    def display_mtime(self) -> str:
        if not self.mtime:
            return "-"
        try:
            return datetime.fromtimestamp(self.mtime).strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            return "-"


_pending_installer: Path | None = None

# Exact basenames never treated as Edge Client installers.
_EXCLUDE_EXACT = {
    "f5wininfo.exe",
    "python.exe",
    "pythonw.exe",
    "py.exe",
}

# Basename markers for this troubleshoot tool (any variant).
_SELF_NAME_MARKERS = (
    "f5_ssl_vpn_troubleshoot",
    "f5vpn_troubleshoot",
    "ncurityf5_vpn_troubleshoot",
)


def set_pending_installer(path: Path | None) -> None:
    """UI sets the installer to use before remove/reinstall or launch."""
    global _pending_installer
    _pending_installer = Path(path) if path else None


def take_pending_installer() -> Path | None:
    """Consume pending installer (one-shot)."""
    global _pending_installer
    path = _pending_installer
    _pending_installer = None
    return path


def peek_pending_installer() -> Path | None:
    return _pending_installer


def installer_search_dir() -> Path:
    """Directory beside the real program executable (not PyInstaller _MEIPASS)."""
    return app_root()


def _self_executable_paths() -> set[Path]:
    paths: set[Path] = set()
    try:
        paths.add(Path(sys.executable).resolve())
    except OSError:
        pass
    if getattr(sys, "frozen", False):
        try:
            paths.add(Path(sys.executable).resolve())
        except OSError:
            pass
    return paths


def is_excluded_installer_path(path: Path) -> bool:
    """Exclude this tool, f5wininfo, and other non-customer installers."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    if resolved in _self_executable_paths():
        return True
    name = path.name.lower()
    if name in _EXCLUDE_EXACT:
        return True
    if any(marker in name for marker in _SELF_NAME_MARKERS):
        return True
    return False


def read_version_strings(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    """Read string values from the Win32 version resource. Missing values are omitted."""
    if not path.exists() or not path.is_file():
        return {}
    found: dict[str, str] = {}
    try:
        import ctypes
        from ctypes import wintypes

        GetFileVersionInfoSizeW = ctypes.windll.version.GetFileVersionInfoSizeW
        GetFileVersionInfoW = ctypes.windll.version.GetFileVersionInfoW
        VerQueryValueW = ctypes.windll.version.VerQueryValueW

        size = GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not GetFileVersionInfoW(str(path), 0, size, buf):
            return {}

        class LANGANDCODEPAGE(ctypes.Structure):
            _fields_ = [("wLanguage", wintypes.WORD), ("wCodePage", wintypes.WORD)]

        lp = ctypes.c_void_p()
        ln = wintypes.UINT()
        if not VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(lp), ctypes.byref(ln)):
            return {}
        if not lp.value or ln.value < 4:
            return {}
        lang = ctypes.cast(lp, ctypes.POINTER(LANGANDCODEPAGE)).contents
        for name in names:
            sub = rf"\StringFileInfo\{lang.wLanguage:04x}{lang.wCodePage:04x}\{name}"
            sp = ctypes.c_void_p()
            sn = wintypes.UINT()
            if VerQueryValueW(buf, sub, ctypes.byref(sp), ctypes.byref(sn)) and sp.value:
                found[name] = ctypes.wstring_at(sp.value).strip()
    except Exception:  # noqa: BLE001
        return {}
    return found


def read_file_version(path: Path) -> str:
    """Best-effort FileVersion via Win32 API (no PowerShell / subprocess).

    Empty string if unavailable — never an error. Safe to call on the GUI thread.
    """
    return read_version_strings(path, ("FileVersion",)).get("FileVersion", "")


def read_msi_properties(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    """Read Property table values from an MSI, opened read-only through msi.dll."""
    found: dict[str, str] = {}
    try:
        import ctypes
        from ctypes import wintypes

        msi = ctypes.WinDLL("msi")
        handle_t = wintypes.ULONG
        msi.MsiOpenDatabaseW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(handle_t)]
        msi.MsiDatabaseOpenViewW.argtypes = [handle_t, wintypes.LPCWSTR, ctypes.POINTER(handle_t)]
        msi.MsiViewExecute.argtypes = [handle_t, handle_t]
        msi.MsiViewFetch.argtypes = [handle_t, ctypes.POINTER(handle_t)]
        msi.MsiRecordGetStringW.argtypes = [
            handle_t, wintypes.UINT, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        msi.MsiCloseHandle.argtypes = [handle_t]

        def _text(record, index: int) -> str:
            size = wintypes.DWORD(4096)
            buf = ctypes.create_unicode_buffer(size.value + 1)
            if msi.MsiRecordGetStringW(record, index, buf, ctypes.byref(size)) != 0:
                return ""
            return buf.value.strip()

        database = handle_t()
        # A null persist value is MSIDBOPEN_READONLY.
        if msi.MsiOpenDatabaseW(str(path), None, ctypes.byref(database)) != 0:
            return {}
        try:
            view = handle_t()
            query = "SELECT `Property`, `Value` FROM `Property`"
            if msi.MsiDatabaseOpenViewW(database, query, ctypes.byref(view)) != 0:
                return {}
            try:
                if msi.MsiViewExecute(view, 0) != 0:
                    return {}
                while True:
                    record = handle_t()
                    if msi.MsiViewFetch(view, ctypes.byref(record)) != 0:
                        break
                    try:
                        key = _text(record, 1)
                        if key in names:
                            found[key] = _text(record, 2)
                    finally:
                        msi.MsiCloseHandle(record)
            finally:
                msi.MsiCloseHandle(view)
        finally:
            msi.MsiCloseHandle(database)
    except Exception:  # noqa: BLE001
        return {}
    return found


def _candidate_from_path(path: Path, *, with_version: bool = False) -> InstallerCandidate | None:
    try:
        if not path.is_file():
            return None
        st = path.stat()
        if st.st_size <= 0:
            return None
    except OSError:
        return None
    if is_excluded_installer_path(path):
        return None
    # Win32 version read only — never PowerShell on GUI/list path.
    version = read_file_version(path) if with_version else ""
    return InstallerCandidate(
        path=path,
        size=st.st_size,
        mtime=st.st_mtime,
        version=version,
    )


def list_installer_candidates(*, with_version: bool = False) -> list[InstallerCandidate]:
    """Search EXE/MSI beside the real app executable. No filename/version ranking.

    Default with_version=False so GUI listing stays non-blocking (stat only).
    """
    from app.reinstall_debug import dbg

    folder = installer_search_dir()
    dbg("installer_search_start", f"dir={folder}")
    if not folder.exists():
        dbg("installer_search_done", "dir_missing count=0")
        return []
    found: list[InstallerCandidate] = []
    seen: set[Path] = set()
    for pat in ("*.exe", "*.msi"):
        for path in folder.glob(pat):
            try:
                key = path.resolve()
            except OSError:
                key = path
            if key in seen:
                continue
            cand = _candidate_from_path(path, with_version=with_version)
            if cand is None:
                continue
            seen.add(key)
            found.append(cand)
    # Stable listing: name only — never auto-prefer newest/mtime/version.
    found.sort(key=lambda c: c.path.name.lower())
    dbg(
        "installer_search_done",
        f"count={len(found)} with_version={with_version} names={[c.path.name for c in found]}",
    )
    return found


_verified_installer_digests: dict[str, str] = {}

# Exact product identity. F5 also signs f5wininfo, the VPN component installer,
# and the installed client programs, so a signature or product name alone does
# not show that a file installs Edge Client.
_EDGE_PRODUCT_NAME = "big-ip edge client"
_EDGE_EXE_DESCRIPTIONS = (
    "f5 big-ip edge client installer",
    "f5 networks big-ip edge client installer",
)
_EDGE_MANUFACTURERS = ("f5, inc.", "f5 networks, inc.")


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _installer_format(path: Path) -> str:
    """Return exe, msi, or empty when the file structure is not an installer."""
    try:
        with path.open("rb") as handle:
            header = handle.read(64)
            if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
                return "msi"
            if not header.startswith(b"MZ") or len(header) < 64:
                return ""
            pe_offset = int.from_bytes(header[0x3C:0x40], "little")
            if pe_offset < 64:
                return ""
            handle.seek(pe_offset)
            if handle.read(4) != b"PE\0\0":
                return ""
            return "exe"
    except OSError:
        return ""


def _plain_name(value: str) -> str:
    text = (value or "").replace("\u00ae", "").replace("\u2122", "")
    return " ".join(text.split()).lower()


def edge_client_package_problem(path: Path) -> str:
    """Empty when the package itself is the Edge Client installer.

    MSI: ProductName and Manufacturer from the Property table.
    EXE: ProductName and FileDescription from the version resource.
    Anything that cannot be read or does not match exactly is rejected.
    """
    kind = _installer_format(path)
    if kind == "msi":
        values = read_msi_properties(path, ("ProductName", "Manufacturer"))
        name = values.get("ProductName", "")
        matched = (
            _plain_name(name) == _EDGE_PRODUCT_NAME
            and _plain_name(values.get("Manufacturer", "")) in _EDGE_MANUFACTURERS
        )
    elif kind == "exe":
        values = read_version_strings(path, ("ProductName", "FileDescription"))
        name = values.get("FileDescription", "") or values.get("ProductName", "")
        matched = (
            _plain_name(values.get("ProductName", "")) == _EDGE_PRODUCT_NAME
            and _plain_name(values.get("FileDescription", "")) in _EDGE_EXE_DESCRIPTIONS
        )
    else:
        name, matched = "", False
    if matched:
        return ""
    return f"Edge Client 설치 패키지가 아닙니다. (파일 정보: {name or '제품 정보 없음'})"


def parse_subject_names(subject: str) -> dict[str, list[str]] | None:
    """Split an X.500 subject into attributes. None when it is malformed.

    Quoted values such as O="F5, Inc." stay whole, so a comma or an attribute
    name inside another value cannot be read as a separate attribute.
    """
    text = (subject or "").strip()
    result: dict[str, list[str]] = {}
    pos = 0
    while pos < len(text):
        eq = text.find("=", pos)
        if eq < 0:
            return None
        key = text[pos:eq].strip().upper()
        if not key or any(ch in key for ch in ',"+;'):
            return None
        pos = eq + 1
        while pos < len(text) and text[pos] == " ":
            pos += 1
        if pos < len(text) and text[pos] == '"':
            pos += 1
            chars: list[str] = []
            while True:
                if pos >= len(text):
                    return None
                if text[pos] == '"':
                    if text[pos + 1 : pos + 2] == '"':
                        chars.append('"')
                        pos += 2
                        continue
                    pos += 1
                    break
                chars.append(text[pos])
                pos += 1
            value = "".join(chars)
            while pos < len(text) and text[pos] == " ":
                pos += 1
            if pos < len(text) and text[pos] not in ",+;":
                return None
        else:
            end = pos
            while end < len(text) and text[end] not in ",+;":
                end += 1
            value = text[pos:end].strip()
            pos = end
        result.setdefault(key, []).append(value)
        pos += 1
    return result


def signer_matches(subject: str, expected: str) -> bool:
    """True when the certificate CN and O are both exactly the expected signer."""
    wanted = (expected or "").strip()
    names = parse_subject_names(subject)
    if not wanted or not names:
        return False
    return names.get("CN") == [wanted] and names.get("O") == [wanted]


def _approved_hash(path: Path, digest: str) -> bool:
    try:
        from app.config import load_config

        approved = load_config().approved_installer_sha256 or {}
    except Exception:  # noqa: BLE001
        return False
    values = {str(value).strip().lower() for value in approved.values()}
    values.update(str(key).strip().lower() for key in approved)
    return digest.lower() in values


def installer_identity_problem(path: Path) -> str:
    """Reject files that are not installer packages before any removal."""
    suffix = path.suffix.lower()
    kind = _installer_format(path)
    if suffix == ".msi" and kind != "msi":
        return "선택한 MSI 파일의 설치 패키지 구조를 확인할 수 없습니다."
    if suffix == ".exe" and kind != "exe":
        return "선택한 파일은 실행 가능한 설치 프로그램 형식이 아닙니다."
    if kind not in ("exe", "msi"):
        return "선택한 파일의 설치 프로그램 형식을 확인할 수 없습니다."
    try:
        digest = _sha256_file(path)
    except OSError as exc:
        return f"설치 파일 내용을 확인할 수 없습니다: {exc}"
    key = str(path.resolve()).lower()
    previous = _verified_installer_digests.get(key)
    if previous and previous != digest:
        return "확인 이후 설치 파일 내용이 변경되어 작업을 중단합니다."
    _verified_installer_digests[key] = digest
    return ""


def installer_approval_problem(
    path: Path,
    *,
    signature_status: str = "",
    signer: str = "",
) -> str:
    """Confirm an approved package before uninstall or install.

    Approval is an exact SHA-256 match in approved_installer_sha256. Without one,
    all of the following are required: a Valid Authenticode signature, a signer
    whose CN and O are exactly expected_signer, and package information that
    identifies the Edge Client installer.
    """
    try:
        digest = _sha256_file(path)
    except OSError as exc:
        return f"설치 파일 내용을 확인할 수 없습니다: {exc}"
    if _approved_hash(path, digest):
        return ""
    status = (signature_status or "").strip()
    subject = (signer or "").strip()
    if not status:
        status, subject, _message, _chain = _authenticode(path)
    expected = "F5, Inc."
    try:
        from app.config import load_config

        expected = str(load_config().expected_signer or expected).strip() or expected
    except Exception:  # noqa: BLE001
        pass
    keep = "기존 설치는 삭제하지 않습니다."
    token = status.replace(" ", "").lower()
    if token in ("", "notsigned"):
        return (
            "승인된 설치 파일인지 확인할 수 없습니다. "
            "서명이 없는 회사 설치 파일은 승인된 해시가 등록된 경우에만 사용할 수 있습니다. " + keep
        )
    if token != "valid":
        return f"승인된 설치 파일이 아닙니다. 서명 상태가 유효하지 않습니다({status}). " + keep
    if not signer_matches(subject, expected):
        return f"승인된 설치 파일이 아닙니다. 서명자가 {expected}와 일치하지 않습니다. " + keep
    package = edge_client_package_problem(path)
    if package:
        return f"승인된 설치 파일이 아닙니다. {package} " + keep
    return ""


def verify_installer_file(
    path: Path,
    log: LogFn | None = None,
    *,
    include_signature_info: bool = False,
) -> VerifyResult:
    """Accessibility and installer-format check.

    By default does not call PowerShell Authenticode (GUI-safe).
    Worker verification with include_signature_info=True also requires
    installer_approval_problem to pass.
    """
    details: list[str] = []
    if not path or not path.exists() or not path.is_file():
        return VerifyResult(False, None, "설치 파일이 없거나 접근할 수 없습니다.")
    if is_excluded_installer_path(path):
        msg = "트러블슈팅 프로그램 또는 진단 도구는 설치 파일로 사용할 수 없습니다."
        _log(log, msg)
        return VerifyResult(False, path, msg, details)
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"설치 파일 정보를 읽을 수 없습니다: {exc}"
        _log(log, msg)
        return VerifyResult(False, path, msg, details)
    if size <= 0:
        msg = "설치 파일 크기가 0입니다. 파일이 손상되었을 수 있습니다."
        _log(log, msg)
        return VerifyResult(False, path, msg, details)
    details.append(f"size={size}")
    try:
        with path.open("rb") as f:
            if not f.read(1):
                msg = "설치 파일을 읽을 수 없습니다. 파일이 손상되었을 수 있습니다."
                _log(log, msg)
                return VerifyResult(False, path, msg, details)
    except OSError as exc:
        msg = f"설치 파일에 접근할 수 없습니다: {exc}"
        _log(log, msg)
        return VerifyResult(False, path, msg, details)

    # GUI path skips Authenticode. Worker path records the signature and then
    # requires approval before any uninstall.
    status = subject = ""
    if include_signature_info:
        status, subject, _msg, chain = (*_authenticode(path), "", "", "")[:4]
        if status:
            details.append(f"signature={status}")
        if subject:
            details.append(f"signer={subject}")
        if chain:
            details.append(f"chain={chain}")

    identity = installer_identity_problem(path)
    if identity:
        details.append(identity)
        _log(log, identity)
        return VerifyResult(False, path, identity, details)

    if include_signature_info:
        approval = installer_approval_problem(path, signature_status=status, signer=subject)
        if approval:
            details.append("approval=rejected")
            details.append(approval)
            _log(log, approval)
            return VerifyResult(False, path, approval, details)
        details.append("승인된 설치 파일 확인 통과")
        return VerifyResult(True, path, "승인된 설치 파일 확인 통과", details)

    details.append("접근성 및 설치 파일 형식 확인 통과")
    return VerifyResult(True, path, "접근성 및 설치 파일 형식 확인 통과", details)


def find_and_verify_installer(log: LogFn | None = None) -> VerifyResult:
    """
    No automatic installer selection (newest/mtime/version scoring removed).
    Prefer UI selection via set_pending_installer / take_pending_installer.
    """
    pending = peek_pending_installer()
    if pending is not None:
        _log(log, f"선택 대기 중인 설치 파일 확인: {pending}")
        return verify_installer_file(pending, log)

    cands = list_installer_candidates(with_version=False)
    if not cands:
        msg = (
            "실행 파일과 같은 폴더에 설치 후보(.exe/.msi)가 없습니다. "
            "고객사 배포 설치 파일을 같은 폴더에 두거나 직접 선택해 주세요."
        )
        _log(log, msg)
        return VerifyResult(False, None, msg)
    msg = (
        f"설치 후보 {len(cands)}개가 있습니다. "
        "최신/수정일 기준 자동 선택은 하지 않습니다. 설치 파일을 먼저 선택해 주세요."
    )
    _log(log, msg)
    return VerifyResult(False, None, msg)


def verify_bundled_f5wininfo(log: LogFn | None = None) -> VerifyResult:
    src = resource_path("tools", "f5wininfo.exe")
    if not src.exists() or not src.is_file() or src.stat().st_size <= 0:
        return VerifyResult(False, None, "번들 f5wininfo.exe 가 없습니다.")

    details = [f"source={src}"]
    status, subject, msg = _authenticode(src)[:3]
    details.append(f"signature={status or 'n/a'}")
    details.append(f"signer={subject or 'n/a'}")
    if status and status not in ("Valid", "NotSigned"):
        reason = f"f5wininfo.exe 서명이 신뢰되지 않습니다 ({status})."
        _log(log, reason)
        return VerifyResult(False, src, reason, details)
    return VerifyResult(True, src, "번들 f5wininfo 확인", details)


def prepare_trusted_f5wininfo(work_dir: Path, log: LogFn | None = None) -> VerifyResult:
    verified = verify_bundled_f5wininfo(log)
    if not verified.ok or verified.path is None:
        return verified
    src = verified.path
    work_dir.mkdir(parents=True, exist_ok=True)
    dest = work_dir / "f5wininfo.exe"
    try:
        need_copy = (
            (not dest.exists())
            or dest.stat().st_size != src.stat().st_size
            or sha256_file(dest) != sha256_file(src)
        )
        if need_copy:
            try:
                run_silent(["taskkill", "/F", "/IM", "f5wininfo.exe"], timeout=15)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.3)
            shutil.copy2(src, dest)
        if sha256_file(dest) != sha256_file(src):
            return VerifyResult(False, None, "작업 폴더 f5wininfo 복사본 무결성 확인 실패")
        return VerifyResult(True, dest, "신뢰된 f5wininfo 준비 완료", verified.details)
    except Exception as exc:  # noqa: BLE001
        _log(log, f"작업 폴더 복사 실패 — 번들 원본 사용: {exc}")
        return VerifyResult(True, src, "번들 원본 사용", verified.details + [str(exc)])


def wait_until_removed(
    log: LogFn | None = None,
    *,
    timeout_sec: int = 600,
    poll_sec: float = 2.0,
    require_clean: bool = True,
) -> tuple[bool, str]:
    """Poll until Edge Client (and Edge-bundled components if require_clean) are gone."""
    t0 = log_step(log, "삭제 대상 구성 요소 검증")
    started = time.monotonic()
    last_info = probe_edge_presence()
    while time.monotonic() - started < timeout_sec:
        info = probe_edge_presence()
        last_info = info
        elapsed = int(time.monotonic() - started)
        done = info.clean_removed if require_clean else (
            info.removed_core and not info.running_processes
        )
        if done:
            msg = f"클린 삭제 확인 ({elapsed}초) — {presence_summary(info)}"
            log_step_done(log, "삭제 대상 구성 요소 검증", t0, msg)
            return True, msg
        if elapsed > 0 and elapsed % 10 == 0:
            _log(log, f"  삭제 검증 중… {elapsed}초 — {presence_summary(info)}")
        time.sleep(poll_sec)

    msg = f"삭제 확인 시간 초과 — {presence_summary(last_info)}"
    _log(log, f"[{_now()}] {msg}")
    return False, msg


def _component_present(key: str, info: PresenceInfo) -> tuple[bool, str]:
    if key == "edge_client":
        ok = info.modern_client or info.has_main_reg
        return ok, presence_summary(info)
    if key == "network_access":
        p = Path(r"C:\Windows\Downloaded Program Files\f5vpn.exe")
        return p.exists(), str(p)
    if key == "application_tunnels":
        p = Path(r"C:\Windows\Downloaded Program Files\TunnelServer.exe")
        return p.exists(), str(p)
    if key == "component_installer":
        ok = info.component_installer not in ("", "MISSING", "ERROR")
        return ok, f"service={info.component_installer}"
    if key == "endpoint_security":
        p = Path(r"C:\Program Files (x86)\F5 Networks\Endpoint Inspector")
        return p.exists(), str(p)
    if key == "windows_logon":
        ok = info.prelogon not in ("", "MISSING", "ERROR")
        return ok, f"service={info.prelogon}"
    if key == "traffic_control":
        ok = info.traffic_srv not in ("", "MISSING", "ERROR")
        return ok, f"service={info.traffic_srv}"
    if key == "dns_relay":
        # Heuristic paths — optional
        cands = [
            Path(r"C:\Program Files (x86)\F5 Networks\DNS Relay Proxy"),
            Path(r"C:\Program Files\F5 Networks\DNS Relay Proxy"),
        ]
        hit = next((c for c in cands if c.exists()), None)
        return hit is not None, str(hit or cands[0])
    if key == "com_api":
        # COM registration / typelib is hard; treat Edge Client reg as soft signal.
        return info.has_main_reg, "reg=BIG-IP Edge Client"
    if key == "base_controls":
        return info.modern_client or info.has_main_reg, "edge client present"
    return False, "unknown"


def evaluate_install_components(log: LogFn | None = None) -> tuple[bool, list[ComponentCheckResult]]:
    info = probe_edge_presence()
    results: list[ComponentCheckResult] = []
    for name, key in REQUIRED_COMPONENT_CHECKS:
        present, detail = _component_present(key, info)
        results.append(ComponentCheckResult(name, key, True, present, detail))
        mark = "OK" if present else "누락"
        _log(log, f"  [필수] {name}: {mark} ({detail})")
    for name, key in OPTIONAL_COMPONENT_CHECKS:
        present, detail = _component_present(key, info)
        results.append(ComponentCheckResult(name, key, False, present, detail))
        mark = "있음" if present else "없음(선택)"
        _log(log, f"  [선택] {name}: {mark} ({detail})")
    required_ok = all(r.present for r in results if r.required)
    return required_ok, results


def wait_until_installed(
    log: LogFn | None = None,
    *,
    timeout_sec: int = 900,
    poll_sec: float = 2.0,
) -> tuple[bool, PresenceInfo]:
    t0 = log_step(log, "설치 완료 검증")
    started = time.monotonic()
    info = probe_edge_presence()
    while time.monotonic() - started < timeout_sec:
        # Prefer waiting for MSI idle between polls (unknown ≠ busy).
        state, detail = _msiexec_busy()
        if state == MSI_STATE_BUSY:
            elapsed = int(time.monotonic() - started)
            if elapsed % 15 == 0:
                _log(log, f"  설치 MSI 진행 중… {elapsed}초 — {detail}")
            time.sleep(poll_sec)
            continue
        if state == MSI_STATE_UNKNOWN:
            _log(log, f"  설치 MSI 상태 확인 실패(구성 요소 검증 계속): {detail}")
        ok, _checks = evaluate_install_components(log)
        info = probe_edge_presence()
        if ok:
            log_step_done(log, "설치 완료 검증", t0, presence_summary(info))
            return True, info
        elapsed = int(time.monotonic() - started)
        if elapsed > 0 and elapsed % 15 == 0:
            _log(log, f"  설치 검증 대기… {elapsed}초 — {presence_summary(info)}")
        time.sleep(poll_sec)
    _log(log, f"[{_now()}] 설치 완료 검증 시간 초과 — {presence_summary(info)}")
    return False, info


def interpret_installer_exit(returncode: int | None) -> str | None:
    if returncode is None:
        return None
    if returncode == 0:
        return None
    if returncode in (1602, 1223):
        return INSTALL_OUTCOME_CANCELLED
    if returncode in (3010, 1641):
        return INSTALL_OUTCOME_REBOOT_REQUIRED
    if returncode in (1603, 1619, 1622, 1633, 1638, 1654):
        return INSTALL_OUTCOME_FAILED
    if returncode != 0:
        return INSTALL_OUTCOME_FAILED
    return None
