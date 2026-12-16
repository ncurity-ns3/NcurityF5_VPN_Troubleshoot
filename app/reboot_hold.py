"""Reboot-pending recovery limits.

The limit stays until Windows reports a later boot time. A new diagnosis,
a different symptom, or restarting this program does not clear it. If the
boot time cannot be read, the limit stays in place.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.paths import appdata_root

_FILE = "reboot_hold.json"

PHASE_LABELS = {
    "idle": "복구 전",
    "command_done": "복구 명령 완료",
    "reboot_pending": "재부팅 대기",
    "post_check_pending": "사후 미검사",
    "post_check_done": "사후 검사 완료",
    "post_check_cancelled": "사후 재진단 중지",
    "user_confirmed": "사용자 증상 해결 확인",
}


def query_windows_boot_time() -> datetime | None:
    """UTC boot time from Win32_OperatingSystem. None when the query fails."""
    from app.winproc import run_silent

    try:
        proc = run_silent(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')",
            ],
            timeout=12,
        )
    except Exception:  # noqa: BLE001
        return None
    if proc.returncode != 0:
        return None
    text = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def boot_is_later(saved: datetime | None, current: datetime | None) -> bool:
    """True only when both boot times were read and the current boot is newer."""
    if saved is None or current is None:
        return False
    if saved.tzinfo is None:
        saved = saved.replace(tzinfo=timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc) > saved.astimezone(timezone.utc)


def hold_path(root: Path | None = None) -> Path:
    return (root if root is not None else appdata_root()) / _FILE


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


def load_reboot_hold(
    root: Path | None = None,
    *,
    current_boot: datetime | None | object = ...,
) -> set[str]:
    """Return actions still blocked. Clears the file only after a confirmed reboot."""
    path = hold_path(root)
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    actions = {str(item) for item in (data.get("actions") or []) if str(item).strip()}
    if not actions:
        return set()
    saved = _parse_boot(data.get("boot_time"))
    current = query_windows_boot_time() if current_boot is ... else current_boot
    if boot_is_later(saved, current if isinstance(current, datetime) or current is None else None):
        try:
            path.unlink()
        except OSError:
            pass
        return set()
    return actions


def save_reboot_hold(
    actions: set[str],
    root: Path | None = None,
    *,
    boot_time: datetime | None | object = ...,
) -> None:
    path = hold_path(root)
    if not actions:
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
        return
    boot = query_windows_boot_time() if boot_time is ... else boot_time
    if not isinstance(boot, datetime):
        boot = None
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "actions": sorted(actions),
        "boot_time": boot.astimezone(timezone.utc).isoformat() if boot else None,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def execution_block_reason(
    *,
    diagnosis_current: bool,
    phase: str,
    action_id: str,
    reboot_hold: set[str],
) -> str:
    """Why a pre-recovery result must not authorize another change.

    During reboot wait, actions outside the hold are still eligible and the
    caller checks them against the current advice.
    """
    if diagnosis_current:
        return ""
    if phase == "reboot_pending" and action_id not in reboot_hold:
        return ""
    if phase == "reboot_pending":
        return ""
    if phase == "post_check_cancelled":
        return "복구 후 재진단이 중지되어 이전 결과로 추가 복구를 실행하지 않습니다."
    return "복구 후 재진단이 끝나기 전에는 복구 전 결과로 추가 복구를 실행하지 않습니다."
