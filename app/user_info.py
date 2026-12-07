"""In-memory + on-disk user-reported case info (for escalation)."""

from __future__ import annotations

import ctypes
import os
import platform
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.paths import troubleshoot_dir


@dataclass
class UserCaseInfo:
    user_id: str = ""
    issue_time: str = ""
    vpn_domain: str = ""
    os_note: str = ""
    symptom: str = ""
    note: str = ""
    access_mode: str = ""  # Edge Client / 브라우저
    frequency: str = ""
    network_env: str = ""
    auto_hostname: str = ""
    auto_windows_user: str = ""
    auto_elevated: str = ""
    auto_arch: str = ""
    saved_at: str = field(default="", repr=False)

    def is_complete(self) -> bool:
        return bool(self.user_id.strip() and self.issue_time.strip() and self.vpn_domain.strip())

    def to_text(self) -> str:
        lines = [
            "===== 사용자 정보 =====",
            f"사용자 계정 (ID) : {self.user_id}",
            f"이슈 발생 시간     : {self.issue_time}",
            f"VPN 접속 도메인    : {self.vpn_domain}",
            f"VPN 접속 방식      : {self.access_mode}",
            f"OS 버전            : {self.os_note}",
            f"증상 / 오류 메시지 : {self.symptom}",
            f"발생 빈도          : {self.frequency}",
            f"접속 환경          : {self.network_env}",
            f"비고               : {self.note}",
            f"저장 시각          : {self.saved_at}",
            "",
            "===== 자동 수집 =====",
            f"Windows 로그인 계정: {self.auto_windows_user or os.environ.get('USERNAME', '')}",
            f"컴퓨터 이름        : {self.auto_hostname or os.environ.get('COMPUTERNAME', '')}",
            f"관리자 권한 실행   : {self.auto_elevated}",
            f"아키텍처           : {self.auto_arch}",
            "",
        ]
        return "\n".join(lines)


_current = UserCaseInfo()


def detect_os_note() -> str:
    try:
        ver = platform.version()
        release = platform.release()
        edition = platform.platform()
        return f"Windows {release} (build {ver}) / {edition}"
    except Exception:  # noqa: BLE001
        return platform.platform()


def detect_auto_fields() -> dict[str, str]:
    elevated = "아니오"
    try:
        elevated = "예" if bool(ctypes.windll.shell32.IsUserAnAdmin()) else "아니오"
    except Exception:  # noqa: BLE001
        pass
    return {
        "auto_hostname": os.environ.get("COMPUTERNAME", ""),
        "auto_windows_user": os.environ.get("USERNAME", ""),
        "auto_elevated": elevated,
        "auto_arch": platform.machine(),
        "os_note": detect_os_note(),
    }


def get_user_info() -> UserCaseInfo:
    return _current


def set_user_info(info: UserCaseInfo) -> Path:
    global _current
    auto = detect_auto_fields()
    if not info.os_note.strip():
        info.os_note = auto["os_note"]
    info.auto_hostname = auto["auto_hostname"]
    info.auto_windows_user = auto["auto_windows_user"]
    info.auto_elevated = auto["auto_elevated"]
    info.auto_arch = auto["auto_arch"]
    info.saved_at = time.strftime("%Y-%m-%d %H:%M:%S")
    _current = info
    base = troubleshoot_dir()
    path = base / "user_info.txt"
    path.write_text(info.to_text(), encoding="utf-8-sig")
    if info.user_id.strip():
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in info.user_id.strip())
        (base / f"user_info_{safe}_{stamp}.txt").write_text(info.to_text(), encoding="utf-8-sig")
    return path


def load_user_info_from_disk() -> UserCaseInfo | None:
    path = troubleshoot_dir() / "user_info.txt"
    if not path.exists():
        return None
    return _current if _current.user_id else None


def as_dict() -> dict:
    return asdict(_current)
