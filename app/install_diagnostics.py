"""Read-only install and launch evidence.

These helpers do not change Windows Installer, certificates, security policy,
or the Edge Client installation. Callers decide what the evidence means.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

_F5_MARKERS = (
    "f5",
    "big-ip",
    "bigip",
    "edge client",
    "f5 networks",
    "f5fpclient",
    "f5vpn",
)
_ERROR_MARKERS = ("1603", "1619", "1622", "1625", "return value 3", "installation failed", "fatal error")
_TRUST_FAIL_STATUSES = {
    "unknownerror",
    "nottrusted",
    "untrustedroot",
    "validbutuntrusted",
    "revoked",
    "revocationcheckfailed",
}
_BLOCK_MARKERS = (
    "applocker",
    "was blocked",
    "blocked by",
    "access is denied by",
    "this program is blocked",
    "software restriction",
    "windows defender",
    "exploit protection",
)


@dataclass
class MsiEventJudgment:
    """F5-related install errors separated from other products' events."""

    f5_errors: list[str] = field(default_factory=list)
    unrelated: int = 0
    untimed: int = 0
    time_known: bool = False


@dataclass
class LaunchEventJudgment:
    crash_modules: list[str] = field(default_factory=list)
    block_evidence: str = ""
    unrelated: int = 0


def signature_status_token(details: list[str]) -> str:
    """First Authenticode status stored by verify_installer_file, without the note."""
    for item in details:
        if item.startswith("signature="):
            raw = item.split("=", 1)[1].strip()
            return raw.split(" ", 1)[0].strip()
    return ""


def signature_kind(status: str) -> str:
    """unsigned is normal for a Customized package. trust_fail is a real chain error."""
    token = (status or "").replace(" ", "").lower()
    if token in ("", "notsigned"):
        return "unsigned"
    if token == "valid":
        return "valid"
    if token in _TRUST_FAIL_STATUSES:
        return "trust_fail"
    if token in ("hashmismatch", "notsignature"):
        return "corrupt"
    return "other"


def parse_service_start(text: str) -> str:
    """Return auto, manual, disabled, or empty when sc qc did not say."""
    upper = (text or "").upper()
    if "DISABLED" in upper:
        return "disabled"
    if "DEMAND_START" in upper or "DEMAND" in upper:
        return "manual"
    if "AUTO_START" in upper:
        return "auto"
    return ""


def _event_blocks(text: str) -> list[str]:
    chunks = re.split(r"Event\[\d+\]:", text or "")
    blocks: list[str] = []
    for chunk in chunks:
        block = chunk.strip()
        if block and ("Date:" in block or "Log Name:" in block):
            blocks.append(block)
    return blocks


def _event_time(block: str) -> datetime | None:
    match = re.search(r"Date:\s*([0-9T:.\-Z+ ]+)", block)
    if not match:
        return None
    raw = match.group(1).strip().replace("Z", "+00:00")
    if " " in raw and "T" not in raw:
        raw = raw.replace(" ", "T", 1)
    # A date without a clock time is not precise enough to tie to this incident.
    if ":" not in raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _near(when: datetime | None, issue: datetime | None, hours: int = 12) -> bool:
    if when is None or issue is None:
        return False
    return abs(when - issue) <= timedelta(hours=hours)


def _is_f5_text(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _F5_MARKERS)


def _is_error_text(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _ERROR_MARKERS)


def classify_msi_events(body: str, issue_time: datetime | None) -> MsiEventJudgment:
    """Keep only F5 install failures close to the reported time.

    Another product's 1603 is counted and then ignored. Events without a time,
    or recorded when the user does not know the failure time, are not a cause.
    """
    result = MsiEventJudgment(time_known=issue_time is not None)
    for block in _event_blocks(body):
        if not _is_error_text(block):
            continue
        if not _is_f5_text(block):
            result.unrelated += 1
            continue
        when = _event_time(block)
        if issue_time is None or not _near(when, issue_time):
            result.untimed += 1
            continue
        line = " ".join(block.split())
        result.f5_errors.append(line[:240])
    return result


def classify_launch_events(body: str, issue_time: datetime | None) -> LaunchEventJudgment:
    """Application crashes and security blocks for the Edge Client executable."""
    result = LaunchEventJudgment()
    for block in _event_blocks(body):
        low = block.lower()
        f5_exe = "f5fpclient" in low or "big-ip edge client" in low
        if not f5_exe:
            if any(marker in low for marker in _BLOCK_MARKERS):
                result.unrelated += 1
            continue
        when = _event_time(block)
        if issue_time is not None and when is not None and not _near(when, issue_time):
            continue
        if issue_time is not None and when is None:
            continue
        if any(marker in low for marker in _BLOCK_MARKERS):
            result.block_evidence = " ".join(block.split())[:240]
            continue
        module = ""
        match = re.search(r"faulting module name:\s*([^,\r\n]+)", block, re.I)
        if match:
            module = match.group(1).strip()
        if "application error" in low or "faulting application" in low or module:
            result.crash_modules.append(module or "unknown")
    return result


def parse_issue_time(raw: str, unknown: bool) -> datetime | None:
    if unknown or not (raw or "").strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def probe_install_storage() -> tuple[str, str]:
    """Return (ok|temp|disk|unknown, detail). Does not delete user files."""
    temp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or r"C:\Windows\Temp")
    try:
        probe = temp / f"f5_vpn_temp_probe_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        return "temp", f"TEMP 쓰기 실패 ({temp}): {exc}"
    try:
        free_gb = shutil.disk_usage("C:\\").free / (1024**3)
    except OSError as exc:
        return "unknown", f"디스크 여유 공간 확인 실패: {exc}"
    if free_gb < 2:
        return "disk", f"C: 여유 공간 {free_gb:.1f} GB"
    return "ok", f"TEMP 쓰기 가능, C: 여유 {free_gb:.1f} GB"


def current_issue_time() -> datetime | None:
    from app.user_info import get_user_info

    info = get_user_info()
    return parse_issue_time(info.issue_time, info.is_issue_time_unknown())
