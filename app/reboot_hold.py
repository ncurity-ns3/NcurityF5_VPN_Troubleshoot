"""Reboot-pending recovery limits.

The limit stays until Windows reports a later boot time. A new diagnosis,
a different symptom, or restarting this program does not clear it. A missing
boot time, a damaged hold file, or a failed save does not clear it either.

The hold is stored for every Windows account that might perform the change.
UAC can relaunch this program as a different administrator, and that account
has a different LOCALAPPDATA, so the shared copy lives under ProgramData.
The current user's copy is kept as well. Fault-sim sessions stay inside
their own app-data folder and do not read or write the real machine file.
"""

from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.paths import appdata_root

_FILE = "reboot_hold.json"
_VERSION = 2

# Pre-recovery diagnosis may authorize only these actions while a reboot is pending
# or the hold file cannot be verified. Anything else is not treated as independent
# merely because it is absent from the saved action list.
INDEPENDENT_RECOVERY_ACTIONS = frozenset({"flush_dns", "collect_logs"})

_STEP_TO_RECOVERY = {
    "launch_verified_installer": "launch_installer",
    "repair_wan_miniports": "repair_wan_miniport",
    "run_dism_scan": "run_dism_restore",
    "run_dism_restore": "run_dism_restore",
}

# Tool and issue steps that change the system but are not recovery ids.
# They must obey an active reboot limit. They do not by themselves start one.
# reboot_now is intentionally absent: rebooting the PC is how the limit ends.
_SYSTEM_CHANGE_STEPS = {
    "remove_edge_client": "reinstall_edge_client",
    "remove_miniports": "repair_wan_miniport",
    "rescan_devices": "repair_wan_miniport",
}

PHASE_LABELS = {
    "idle": "복구 전",
    "command_done": "복구 명령 완료",
    "reboot_pending": "재부팅 대기",
    "post_check_pending": "사후 미검사",
    "post_check_done": "사후 검사 완료",
    "post_check_cancelled": "사후 재진단 중지",
    "user_confirmed": "사용자 증상 해결 확인",
}

_BOOT_QUERY_FAILED = "Windows 부팅 시각을 확인하지 못해 재부팅 제한을 유지합니다."
_BASELINE_MISSING = "재부팅 제한에 기준 부팅 시각이 없어 재부팅 여부를 확인할 수 없습니다. 제한을 유지합니다."
_INTERRUPTED = "이전 실행에서 시스템 변경이 끝나기 전에 프로그램이 종료되었습니다. 재부팅 전까지 해당 복구를 다시 실행하지 않습니다."


@dataclass
class HoldState:
    actions: set[str] = field(default_factory=set)
    storage_ok: bool = True
    notices: list[str] = field(default_factory=list)
    pending_action: str = ""
    pending_added: set[str] = field(default_factory=set)
    cleared_by_boot: bool = False

    @property
    def notice(self) -> str:
        return " ".join(item for item in self.notices if item)


@dataclass
class SaveResult:
    ok: bool
    error: str = ""
    warning: str = ""


def recovery_id_for_step(step_id: str) -> str:
    """Map a worker step to the recovery it belongs to.

    Diagnosis, data collection, and PC reboot return an empty id.
    System-change steps such as client removal or device rescan map to the
    recovery they affect, so an active reboot limit cannot be skipped.
    """
    if step_id == "reboot_now":
        return ""
    if step_id in _STEP_TO_RECOVERY:
        return _STEP_TO_RECOVERY[step_id]
    if step_id in _SYSTEM_CHANGE_STEPS:
        return _SYSTEM_CHANGE_STEPS[step_id]
    from app.user_symptoms import RECOVERY_ACTIONS

    if step_id in RECOVERY_ACTIONS:
        return step_id
    return ""


def step_arms_reboot_guard(step_id: str) -> bool:
    """True when starting this step must record a new reboot limit first.

    Aliased system-change steps only honor a limit that already applies.
    """
    if step_id in _SYSTEM_CHANGE_STEPS or step_id == "reboot_now":
        return False
    return is_reboot_risk_action(recovery_id_for_step(step_id))


def step_changes_system(step_id: str) -> bool:
    """True when this step must take the machine-wide recovery lock.

    Read-only diagnosis, data collection, DNS flush, and PC reboot do not.
    """
    if not step_id or step_id == "reboot_now":
        return False
    recovery_id = recovery_id_for_step(step_id)
    if not recovery_id or recovery_id in INDEPENDENT_RECOVERY_ACTIONS:
        return False
    return True


RECOVERY_BUSY_MESSAGE = (
    "다른 복구 작업이 진행 중이에요. "
    "PC 설정을 바꾸는 작업은 한 번에 하나만 진행할 수 있어요. "
    "진행 중인 작업이 끝난 뒤 다시 시도해 주세요."
)


def is_reboot_risk_action(action_id: str) -> bool:
    """True when this recovery can leave the system waiting on a reboot."""
    if not action_id:
        return False
    from app.judgment import reboot_blocked_actions

    return action_id in reboot_blocked_actions(action_id)


_boot_scope = threading.local()


@contextmanager
def reuse_boot_time_query():
    """Reuse one boot-time result, including a failed result, within one operation.

    The cached value ends with the operation, so a later operation queries again.
    A failed query stays failed inside the operation and does not clear a limit.
    """
    depth = getattr(_boot_scope, "depth", 0)
    if depth == 0:
        _boot_scope.has_value = False
        _boot_scope.value = None
    _boot_scope.depth = depth + 1
    try:
        yield
    finally:
        _boot_scope.depth = depth
        if depth == 0:
            _boot_scope.has_value = False
            _boot_scope.value = None


def query_windows_boot_time() -> datetime | None:
    """UTC boot time from the Windows kernel. None when the query fails."""
    from app.ui_timing import timed

    if getattr(_boot_scope, "depth", 0) and getattr(_boot_scope, "has_value", False):
        from app.ui_timing import log_timing

        log_timing("query_windows_boot_time source=reused", "reuse")
        return _boot_scope.value
    with timed("query_windows_boot_time source=kernel"):
        value = _query_kernel_boot_time()
    if getattr(_boot_scope, "depth", 0):
        _boot_scope.has_value = True
        _boot_scope.value = value
    return value


def _query_kernel_boot_time() -> datetime | None:
    """Read the kernel boot time without starting PowerShell.

    SystemTimeOfDayInformation.BootTime matches Win32_OperatingSystem.LastBootUpTime,
    which earlier hold files stored. None is returned when the value cannot be read.
    """
    import ctypes
    from ctypes import wintypes
    from datetime import timedelta

    if os.name != "nt":
        return None

    class _SystemTimeOfDayInformation(ctypes.Structure):
        _fields_ = [
            ("BootTime", ctypes.c_longlong),
            ("CurrentTime", ctypes.c_longlong),
            ("TimeZoneBias", ctypes.c_longlong),
            ("TimeZoneId", wintypes.ULONG),
            ("Reserved", wintypes.ULONG),
            ("BootTimeBias", ctypes.c_ulonglong),
            ("SleepTimeBias", ctypes.c_ulonglong),
        ]

    try:
        info = _SystemTimeOfDayInformation()
        returned = wintypes.ULONG()
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtQuerySystemInformation.argtypes = [
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        ]
        ntdll.NtQuerySystemInformation.restype = ctypes.c_long
        status = ntdll.NtQuerySystemInformation(
            3, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned)
        )
    except Exception:  # noqa: BLE001
        return None
    if status != 0 or info.BootTime <= 0:
        return None
    boot = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=info.BootTime / 10)
    if boot > datetime.now(timezone.utc) + timedelta(minutes=5):
        return None
    if boot.year < 2000:
        return None
    return boot


def boot_is_later(saved: datetime | None, current: datetime | None) -> bool:
    """True only when both boot times were read and the current boot is newer."""
    if saved is None or current is None:
        return False
    if saved.tzinfo is None:
        saved = saved.replace(tzinfo=timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc) > saved.astimezone(timezone.utc)


def _fault_sim_active() -> bool:
    return os.environ.get("F5_VPN_FAULT_SIM", "").strip() in ("1", "true", "TRUE", "yes", "YES")


def hold_files(root: Path | None = None) -> list[Path]:
    """Files that together decide the reboot limit.

    An explicit root is a single test or caller-selected folder.
    Otherwise the machine-wide file is first, then the current user's file.
    """
    if root is not None:
        return [root / _FILE]
    if _fault_sim_active():
        return [appdata_root() / _FILE]
    machine = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData") / "F5_VPN_Troubleshoot" / _FILE
    user = appdata_root() / _FILE
    if machine == user:
        return [machine]
    return [machine, user]


def hold_path(root: Path | None = None) -> Path:
    """Primary hold file. Kept for callers that need one path."""
    return hold_files(root)[0]


def recovery_lock_path() -> Path:
    """Identity of the machine-wide recovery lock.

    A normal run uses the ProgramData hold location. Fault-sim and tests
    that redirect the hold file get a different identity, so they do not
    take the real PC lock.
    """
    return hold_path().with_name("recovery_run.lock")


def _known_programdata() -> Path:
    """Windows ProgramData folder, ignoring a redirected PROGRAMDATA variable."""
    import ctypes
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", wintypes.BYTE * 8),
        ]

    folder_id = _GUID(
        0x62AB5D82,
        0xFDC1,
        0x4DC3,
        (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97),
    )
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [
        ctypes.POINTER(_GUID),
        wintypes.DWORD,
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_wchar_p),
    ]
    shell.SHGetKnownFolderPath.restype = ctypes.HRESULT
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    raw = ctypes.c_wchar_p()
    if shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(raw)) != 0 or not raw.value:
        return Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
    try:
        return Path(raw.value)
    finally:
        ole.CoTaskMemFree(raw)


def _recovery_mutex_name() -> str:
    import hashlib

    path = str(recovery_lock_path()).replace("/", "\\").lower()
    real = str(_known_programdata() / "F5_VPN_Troubleshoot" / "recovery_run.lock").replace("/", "\\").lower()
    if not _fault_sim_active() and path == real:
        return "Global\\F5_VPN_Troubleshoot_RecoveryRun"
    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]
    return "Local\\F5VpnRecovery_" + digest


_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x00000080


def _mutex_api():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.ReleaseMutex.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _null_dacl_security():
    """Security attributes that let any Windows account wait on the mutex.

    The buffer must stay alive for the CreateMutex call, so both objects
    are returned.
    """
    import ctypes
    from ctypes import wintypes

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.InitializeSecurityDescriptor.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi.InitializeSecurityDescriptor.restype = wintypes.BOOL
    advapi.SetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        ctypes.c_void_p,
        wintypes.BOOL,
    ]
    advapi.SetSecurityDescriptorDacl.restype = wintypes.BOOL
    descriptor = ctypes.create_string_buffer(64)
    if not advapi.InitializeSecurityDescriptor(ctypes.addressof(descriptor), 1):
        return None
    if not advapi.SetSecurityDescriptorDacl(ctypes.addressof(descriptor), True, None, False):
        return None
    attributes = _SecurityAttributes()
    attributes.nLength = ctypes.sizeof(_SecurityAttributes)
    attributes.lpSecurityDescriptor = ctypes.addressof(descriptor)
    attributes.bInheritHandle = False
    return attributes, descriptor


class RecoveryRunLock:
    """One system-changing recovery for the whole PC.

    The mutex is abandoned when the owning process dies, so a crash does
    not leave recovery blocked forever. The reboot-hold file is separate
    and stays in place.
    """

    def __init__(self) -> None:
        self._handle = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> bool:
        """Return False when another process already holds the lock."""
        if self._handle is not None:
            return True
        if os.name != "nt":
            return False
        kernel = _mutex_api()
        name = _recovery_mutex_name()
        security_address = None
        security_keepalive = None
        if name.startswith("Global\\"):
            security_keepalive = _null_dacl_security()
            if security_keepalive is not None:
                import ctypes

                security_address = ctypes.addressof(security_keepalive[0])
        handle = kernel.CreateMutexW(security_address, False, name)
        if not handle:
            return False
        waited = kernel.WaitForSingleObject(handle, 0)
        if waited in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            self._handle = handle
            return True
        kernel.CloseHandle(handle)
        return False

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if not handle or os.name != "nt":
            return
        kernel = _mutex_api()
        kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def _parse_boot(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _known_actions() -> frozenset[str]:
    from app.user_symptoms import RECOVERY_ACTIONS

    return frozenset(RECOVERY_ACTIONS)


def _parse_payload(data: object) -> tuple[set[str], datetime | None, str, set[str]]:
    """Return actions, boot time, pending action, and ids added for that pending action."""
    if not isinstance(data, dict):
        raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
    version = data.get("version", _VERSION)
    if not isinstance(version, int) or version not in (1, 2):
        raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
    if "actions" not in data or not isinstance(data.get("actions"), list):
        raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
    if "boot_time" in data and data.get("boot_time") is not None and not isinstance(data.get("boot_time"), str):
        raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
    known = _known_actions()
    actions: set[str] = set()
    for item in data["actions"]:
        if not isinstance(item, str) or item not in known:
            raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
        actions.add(item)
    pending_action = ""
    pending_added: set[str] = set()
    if "pending" in data and data.get("pending") is not None:
        pending = data.get("pending")
        if not isinstance(pending, dict):
            raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
        action = pending.get("action")
        added = pending.get("added")
        if not isinstance(action, str) or action not in known or not isinstance(added, list):
            raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
        for item in added:
            if not isinstance(item, str) or item not in known:
                raise ValueError("재부팅 제한 파일의 형식이 올바르지 않습니다.")
            pending_added.add(item)
        pending_action = action
        actions.add(action)
        actions |= pending_added
    return actions, _parse_boot(data.get("boot_time")), pending_action, pending_added


def _read_text(path: Path) -> tuple[str, str]:
    """Return (missing|ok|error, text or message). Permission errors stay errors."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            return "ok", handle.read()
    except FileNotFoundError:
        return "missing", ""
    except OSError as exc:
        return "error", f"재부팅 제한 파일을 읽지 못했습니다. 시스템 변경 복구는 실행하지 않습니다. ({exc})"


@dataclass
class _OneFile:
    missing: bool = False
    storage_ok: bool = True
    notice: str = ""
    actions: set[str] = field(default_factory=set)
    boot: datetime | None = None
    pending_action: str = ""
    pending_added: set[str] = field(default_factory=set)


def _load_one(path: Path) -> _OneFile:
    status, text = _read_text(path)
    if status == "missing":
        return _OneFile(missing=True)
    if status == "error":
        return _OneFile(storage_ok=False, notice=text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return _OneFile(
            storage_ok=False,
            notice="재부팅 제한 파일이 손상되었습니다. 시스템 변경 복구는 실행하지 않습니다.",
        )
    try:
        actions, boot, pending_action, pending_added = _parse_payload(data)
    except ValueError:
        return _OneFile(
            storage_ok=False,
            notice="재부팅 제한 파일의 형식이 올바르지 않습니다. 시스템 변경 복구는 실행하지 않습니다.",
        )
    return _OneFile(
        actions=actions,
        boot=boot,
        pending_action=pending_action,
        pending_added=pending_added,
    )


def load_reboot_hold(
    root: Path | None = None,
    *,
    current_boot: datetime | None | object = ...,
    paths: list[Path] | None = None,
) -> HoldState:
    """Return actions still blocked. Never treats a broken file as no limit."""
    files = list(paths) if paths is not None else hold_files(root)
    loaded: list[tuple[Path, _OneFile]] = []
    notices: list[str] = []
    storage_ok = True
    for path in files:
        one = _load_one(path)
        if one.missing:
            continue
        if not one.storage_ok:
            storage_ok = False
            if one.notice and one.notice not in notices:
                notices.append(one.notice)
            continue
        if one.actions or one.pending_action:
            loaded.append((path, one))
    if not storage_ok:
        actions: set[str] = set()
        pending_action = ""
        pending_added: set[str] = set()
        for _path, one in loaded:
            actions |= set(one.actions)
            if one.pending_action and not pending_action:
                pending_action = one.pending_action
                pending_added = set(one.pending_added)
        if pending_action and _INTERRUPTED not in notices:
            notices.append(_INTERRUPTED)
        return HoldState(
            actions=actions,
            storage_ok=False,
            notices=notices,
            pending_action=pending_action,
            pending_added=pending_added,
        )
    if not loaded:
        return HoldState()

    current = query_windows_boot_time() if current_boot is ... else current_boot
    if not isinstance(current, datetime):
        current = None
    actions = set()
    pending_action = ""
    pending_added = set()
    kept_without_baseline = False
    saw_pending = False
    saw_later_boot = False
    for path, one in loaded:
        if boot_is_later(one.boot, current):
            saw_later_boot = True
            try:
                path.unlink()
            except OSError as exc:
                storage_ok = False
                actions |= set(one.actions)
                notice = f"재부팅은 확인했지만 제한 파일을 지우지 못했습니다. 제한을 유지합니다. ({exc})"
                if notice not in notices:
                    notices.append(notice)
                if one.pending_action and not pending_action:
                    pending_action = one.pending_action
                    pending_added = set(one.pending_added)
            continue
        actions |= set(one.actions)
        if one.boot is None:
            kept_without_baseline = True
        if one.pending_action:
            saw_pending = True
            if not pending_action:
                pending_action = one.pending_action
                pending_added = set(one.pending_added)
    if actions and current is None and _BOOT_QUERY_FAILED not in notices:
        notices.append(_BOOT_QUERY_FAILED)
    if actions and kept_without_baseline and current is not None and _BASELINE_MISSING not in notices:
        notices.append(_BASELINE_MISSING)
    if actions and saw_pending and _INTERRUPTED not in notices:
        notices.append(_INTERRUPTED)
    return HoldState(
        actions=actions,
        storage_ok=storage_ok,
        notices=notices,
        pending_action=pending_action,
        pending_added=pending_added,
        cleared_by_boot=saw_later_boot and storage_ok and not actions,
    )


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def save_reboot_hold(
    actions: set[str],
    root: Path | None = None,
    *,
    boot_time: datetime | None | object = ...,
    pending_action: str = "",
    pending_added: set[str] | None = None,
    paths: list[Path] | None = None,
) -> SaveResult:
    """Atomically replace the hold file. Failures are returned, not raised."""
    targets = list(paths) if paths is not None else hold_files(root)
    if not targets:
        return SaveResult(False, "재부팅 제한을 저장할 위치가 없습니다.")
    try:
        if not actions and not pending_action:
            errors: list[str] = []
            for path in targets:
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    errors.append(f"{path.name}: {exc}")
            if errors:
                return SaveResult(False, "재부팅 제한 파일을 삭제하지 못했습니다. 제한을 유지합니다. " + "; ".join(errors))
            return SaveResult(True)
        boot = query_windows_boot_time() if boot_time is ... else boot_time
        if not isinstance(boot, datetime):
            boot = None
        payload: dict[str, object] = {
            "version": _VERSION,
            "actions": sorted(actions),
            "boot_time": boot.astimezone(timezone.utc).isoformat() if boot else None,
        }
        if pending_action:
            payload["pending"] = {
                "action": pending_action,
                "added": sorted(pending_added or ()),
            }
        text = json.dumps(payload, ensure_ascii=False)
        try:
            _atomic_write(targets[0], text)
        except OSError as exc:
            return SaveResult(False, f"재부팅 제한을 저장하지 못했습니다. 시스템 변경을 시작하지 않습니다. ({exc})")
        warnings: list[str] = []
        for path in targets[1:]:
            try:
                _atomic_write(path, text)
            except OSError as exc:
                warnings.append(f"{path.name}: {exc}")
        warning = ""
        if warnings:
            warning = "공통 재부팅 제한은 저장했습니다. 사용자 프로필 복사본 저장에 실패했습니다. " + "; ".join(warnings)
        return SaveResult(True, warning=warning)
    except Exception as exc:  # noqa: BLE001
        return SaveResult(False, f"재부팅 제한을 저장하지 못했습니다. 시스템 변경을 시작하지 않습니다. ({exc})")


@contextmanager
def _hold_lock(path: Path):
    """Serialize read-merge-write across processes. One byte lock beside the hold file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    handle = lock_path.open("a+b")
    locked = False
    try:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        handle.close()


def commit_reboot_hold(
    local: set[str],
    *,
    drop_ids: set[str] | None = None,
    pending_action: str = "",
    pending_added: set[str] | None = None,
    keep_local_on_clear: bool = False,
    paths: list[Path] | None = None,
    boot_time: datetime | None | object = ...,
) -> tuple[HoldState, SaveResult]:
    """Save this process's hold without dropping a newer shared restriction.

    Another running copy, or another Windows account, writes the same machine
    file. The lock reloads that file and unions it. A confirmed later boot
    clears a stale local set unless this call is recording a new change.
    """
    targets = list(paths) if paths is not None else hold_files()
    if not targets:
        empty = HoldState(storage_ok=False, notices=["재부팅 제한을 저장할 위치가 없습니다."])
        return empty, SaveResult(False, empty.notice)
    try:
        with reuse_boot_time_query(), _hold_lock(targets[0]):
            state = load_reboot_hold(paths=targets, current_boot=boot_time)
            loaded_actions = set(state.actions)
            if not state.storage_ok:
                state.actions = loaded_actions | set(local)
                return state, SaveResult(
                    False,
                    state.notice or "재부팅 제한 저장소를 확인하지 못했습니다. 시스템 변경을 시작하지 않습니다.",
                )
            if state.cleared_by_boot and not keep_local_on_clear:
                merged: set[str] = set()
            elif state.cleared_by_boot:
                merged = set(local)
            else:
                merged = (loaded_actions - set(drop_ids or ())) | set(local)
                if drop_ids:
                    merged -= set(drop_ids)
            pending = pending_action if merged else ""
            added = set(pending_added or ()) if pending else set()
            saved = save_reboot_hold(
                merged,
                paths=targets,
                boot_time=boot_time,
                pending_action=pending,
                pending_added=added,
            )
            if not saved.ok:
                state.actions = loaded_actions | set(local)
                state.storage_ok = False
                return state, saved
            state.actions = merged
            state.pending_action = pending
            state.pending_added = added
            state.cleared_by_boot = state.cleared_by_boot and not merged
            return state, saved
    except Exception as exc:  # noqa: BLE001
        failed = HoldState(
            actions=set(local),
            storage_ok=False,
            notices=[f"재부팅 제한을 저장하지 못했습니다. 시스템 변경을 시작하지 않습니다. ({exc})"],
        )
        return failed, SaveResult(False, failed.notice)


def execution_block_reason(
    *,
    diagnosis_current: bool,
    phase: str,
    action_id: str,
    reboot_hold: set[str],
    reboot_wait: bool = False,
    storage_unverified: bool = False,
    storage_error: str = "",
) -> str:
    """Why this action must not change the system.

    During reboot wait, only explicitly independent actions may use the
    pre-recovery diagnosis. Not being listed in the hold is not enough.
    """
    if storage_unverified and action_id not in INDEPENDENT_RECOVERY_ACTIONS:
        return (
            "PC를 다시 시작해야 하는 상태인지 확인하지 못해 이 작업은 진행하지 않아요. "
            "PC를 다시 시작한 뒤 다시 점검해 주세요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요."
        )
    waiting = reboot_wait or phase == "reboot_pending"
    if waiting:
        if action_id in INDEPENDENT_RECOVERY_ACTIONS:
            return ""
        if action_id in reboot_hold:
            message = "PC를 다시 시작한 뒤에 이 작업을 다시 진행할 수 있어요."
        else:
            message = "PC를 다시 시작하기 전에는 주소 조회 정보 정리와 기술지원 자료 수집만 진행할 수 있어요."
        return message
    if diagnosis_current:
        return ""
    if phase == "post_check_cancelled":
        return "복구 후 점검이 중지되었어요. 다시 점검한 뒤 추가 작업을 진행해 주세요."
    return "복구 후 점검이 끝난 뒤에 추가 작업을 진행할 수 있어요."
