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
    """Coarse Authenticode token. Prefer classify_signature for a decision."""
    token = (status or "").replace(" ", "").lower()
    if token in ("", "notsigned"):
        return "unsigned"
    if token == "valid":
        return "valid"
    if token == "revoked":
        return "revoked"
    if token == "revocationcheckfailed":
        return "revocation_check"
    if token == "unknownerror":
        return "unknown_error"
    if token in _TRUST_FAIL_STATUSES:
        return "trust_fail"
    if token in ("hashmismatch", "notsignature"):
        return "corrupt"
    return "other"


_SECTIGO_MARKERS = ("sectigo", "usertrust", "code signing root r46", "ca ev r36")
_BLOCK_EVENT_IDS = {8004, 8007, 8022, 1117, 1121, 3033, 3077}
_AUDIT_EVENT_IDS = {8003, 8006, 8021, 1122, 3034, 3076}
_ALLOW_EVENT_IDS = {8002, 8005, 8020}
_MSI_FAILURE_IDS = {10005, 11708}


@dataclass(frozen=True)
class SignatureJudgment:
    """What one selected installer's Authenticode result is allowed to decide."""

    path_name: str = ""
    status: str = ""
    signer: str = ""
    chain: str = ""
    kind: str = "query"  # unsigned valid corrupt revoked revocation_check sectigo_trust unrelated_trust unknown_error query
    blocks_execution: bool = False
    sectigo_related: bool = False


@dataclass(frozen=True)
class SecurityJudgment:
    block_evidence: str = ""
    allows: int = 0
    audits: int = 0
    untimed: int = 0
    query_failed: bool = False


def _sectigo_text(signer: str, chain: str, message: str) -> bool:
    blob = f"{signer}\n{chain}\n{message}".lower()
    return any(marker in blob for marker in _SECTIGO_MARKERS)


def classify_signature(
    status: str,
    *,
    signer: str = "",
    message: str = "",
    chain: str = "",
    path_name: str = "",
) -> SignatureJudgment:
    """Separate unsigned, revocation, query failure, and a real Sectigo chain gap.

    UnknownError is a Sectigo cause only when the signer or chain names Sectigo.
    NotSigned is not a signature fault. installer_approval_problem decides
    separately whether an unsigned package has an approved hash.
    """
    token = (status or "").replace(" ", "").lower()
    sectigo = _sectigo_text(signer, chain, message)
    kind = "query"
    blocks = False
    related = False
    if token == "notsigned":
        kind = "unsigned"
    elif token == "valid":
        kind = "valid"
    elif token in ("hashmismatch", "notsignature"):
        kind = "corrupt"
        blocks = True
    elif token == "revoked":
        kind = "revoked"
        blocks = True
    elif token == "revocationcheckfailed":
        kind = "revocation_check"
    elif token == "unknownerror":
        if sectigo:
            kind = "sectigo_trust"
            blocks = True
            related = True
        else:
            kind = "unknown_error"
    elif token in ("nottrusted", "untrustedroot", "validbutuntrusted"):
        if sectigo:
            kind = "sectigo_trust"
            related = True
        else:
            kind = "unrelated_trust"
        blocks = True
    elif not token:
        kind = "query"
    else:
        kind = "query"
    return SignatureJudgment(
        path_name=path_name,
        status=status or "",
        signer=signer,
        chain=chain,
        kind=kind,
        blocks_execution=blocks,
        sectigo_related=related,
    )


def signature_fields(details: list[str]) -> tuple[str, str, str]:
    """status, signer, chain stored by verify_installer_file."""
    status = signature_status_token(details)
    signer = ""
    chain = ""
    for item in details:
        if item.startswith("signer="):
            signer = item.split("=", 1)[1].strip()
        elif item.startswith("chain="):
            chain = item.split("=", 1)[1].strip()
    return status, signer, chain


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
    """Application Error crashes for the Edge Client executable.

    Security blocks are decided from AppLocker, Defender, and Code Integrity
    event IDs, not from words in this Application log.
    A crash is this incident's cause only when the issue time is known and near.
    """
    result = LaunchEventJudgment()
    for block in _event_blocks(body):
        low = block.lower()
        f5_exe = "f5fpclient" in low or "big-ip edge client" in low
        if not f5_exe:
            continue
        when = _event_time(block)
        if issue_time is None or not _near(when, issue_time):
            continue
        module = ""
        match = re.search(r"faulting module name:\s*([^,\r\n]+)", block, re.I)
        if match:
            module = match.group(1).strip()
        if "application error" in low or "faulting application" in low or module:
            result.crash_modules.append(module or "unknown")
    return result


def local_timezone():
    """The PC's current timezone. User-entered issue times use this, not UTC."""
    tz = datetime.now().astimezone().tzinfo
    return tz or timezone.utc


def parse_issue_time(raw: str, unknown: bool, local_tz=None) -> datetime | None:
    """Interpret a user clock time in the PC timezone and return UTC."""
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
        parsed = parsed.replace(tzinfo=local_tz or local_timezone())
    return parsed.astimezone(timezone.utc)


def _xml_events(body: str) -> list[str]:
    return re.findall(r"<Event\b.*?</Event>", body or "", flags=re.I | re.S)


def _xml_event_id(block: str) -> int | None:
    match = re.search(r"<EventID[^>]*>(\d+)</EventID>", block, re.I)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _xml_system_time(block: str) -> datetime | None:
    match = re.search(r"SystemTime\s*=\s*['\"]([^'\"]+)['\"]", block, re.I)
    if not match:
        return None
    return _event_time("Date: " + match.group(1).strip())


def _xml_data_text(block: str) -> str:
    parts = re.findall(r"<Data\b[^>]*>(.*?)</Data>", block, flags=re.I | re.S)
    message = re.findall(r"<Message\b[^>]*>(.*?)</Message>", block, flags=re.I | re.S)
    return " ".join(part.strip() for part in [*parts, *message] if part.strip())


def classify_msi_xml(body: str, issue_time: datetime | None) -> MsiEventJudgment:
    """MsiInstaller failures from EventID and EventData, compared in UTC."""
    result = MsiEventJudgment(time_known=issue_time is not None)
    for block in _xml_events(body):
        event_id = _xml_event_id(block)
        if event_id not in _MSI_FAILURE_IDS:
            continue
        data = _xml_data_text(block)
        if not _is_f5_text(data):
            result.unrelated += 1
            continue
        when = _xml_system_time(block)
        if issue_time is None or not _near(when, issue_time):
            result.untimed += 1
            continue
        result.f5_errors.append(f"EventID {event_id}: {' '.join(data.split())[:200]}")
    return result


def classify_install_events(body: str, issue_time: datetime | None) -> MsiEventJudgment:
    if "<Event" in (body or ""):
        return classify_msi_xml(body, issue_time)
    return classify_msi_events(body, issue_time)


def _target_match(text: str, targets: tuple[str, ...]) -> bool:
    low = text.lower()
    if any(target and target.lower() in low for target in targets):
        return True
    return any(marker in low for marker in ("f5fpclient", "f5vpn", "big-ip edge", "edge client"))


def classify_security_events(
    body: str,
    issue_time: datetime | None,
    targets: tuple[str, ...] = (),
) -> SecurityJudgment:
    """Allow, audit, and block are different event IDs. A product name is not a block.

    Without a known issue time, an older block event is not this incident's cause.
    """
    allows = 0
    audits = 0
    untimed = 0
    evidence = ""
    for block in _xml_events(body):
        event_id = _xml_event_id(block)
        data = _xml_data_text(block)
        if event_id in _ALLOW_EVENT_IDS:
            allows += 1
            continue
        if event_id in _AUDIT_EVENT_IDS:
            audits += 1
            continue
        if event_id not in _BLOCK_EVENT_IDS:
            continue
        if not _target_match(data, targets):
            continue
        when = _xml_system_time(block)
        if issue_time is None or not _near(when, issue_time):
            untimed += 1
            continue
        evidence = f"EventID {event_id}: {' '.join(data.split())[:200]}"
    return SecurityJudgment(
        block_evidence=evidence,
        allows=allows,
        audits=audits,
        untimed=untimed,
    )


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


_SECURITY_CHANNELS = (
    (
        "Microsoft-Windows-AppLocker/EXE and DLL",
        "(EventID=8002 or EventID=8003 or EventID=8004)",
    ),
    (
        "Microsoft-Windows-AppLocker/MSI and Script",
        "(EventID=8005 or EventID=8006 or EventID=8007)",
    ),
    (
        "Microsoft-Windows-Windows Defender/Operational",
        "(EventID=1117 or EventID=1121 or EventID=1122)",
    ),
    (
        "Microsoft-Windows-CodeIntegrity/Operational",
        "(EventID=3033 or EventID=3034 or EventID=3076 or EventID=3077)",
    ),
)


def read_security_event_xml(run_command) -> tuple[str, bool]:
    """Query block, audit, and allow IDs as XML. True means every channel failed."""
    bodies: list[str] = []
    failures = 0
    for channel, xpath_ids in _SECURITY_CHANNELS:
        try:
            code, body = run_command(
                [
                    "wevtutil",
                    "qe",
                    channel,
                    f"/q:*[System[{xpath_ids}]]",
                    "/c:20",
                    "/f:xml",
                    "/rd:true",
                ]
            )
        except Exception:  # noqa: BLE001
            failures += 1
            continue
        if code != 0 and not (body or "").strip():
            failures += 1
            continue
        if body:
            bodies.append(body)
    return "\n".join(bodies), failures == len(_SECURITY_CHANNELS)


def security_targets_for(path: Path | None = None) -> tuple[str, ...]:
    names = ["f5fpclient", "f5vpn"]
    if path is not None:
        names.append(path.name)
        names.append(str(path))
    return tuple(names)


def judge_security_block(body: str, *, query_failed: bool = False, path: Path | None = None) -> SecurityJudgment:
    judged = classify_security_events(body, current_issue_time(), security_targets_for(path))
    if query_failed and not judged.block_evidence:
        return SecurityJudgment(query_failed=True, allows=judged.allows, audits=judged.audits, untimed=judged.untimed)
    return judged


_INSTALLER_GATE_STEPS = frozenset(
    {
        "remove_edge_client",
        "reinstall_edge_client",
        "launch_verified_installer",
    }
)


def installer_gate_applies(step_ids: list[str]) -> bool:
    return any(step_id in _INSTALLER_GATE_STEPS for step_id in step_ids)


def installer_gate_block(step_ids: list[str]) -> str:
    """Block message for a selected installer, before any install or removal starts.

    Empty when these steps do not use a selected file or the file may proceed.
    """
    if not installer_gate_applies(step_ids):
        return ""
    from app.edge_install import peek_pending_installer

    pending = peek_pending_installer()
    if pending is None:
        return ""
    return selected_installer_block(pending)


def selected_installer_block(path: Path) -> str:
    """Re-check the file the user selected. Empty means install may continue.

    A different candidate's defect is not consulted. Unsigned customer packages
    are allowed only when the file hash is on the approved list.
    This does not delete the installed product.
    """
    from app.edge_install import _authenticode, installer_approval_problem, verify_installer_file

    verified = verify_installer_file(path, include_signature_info=False)
    if not verified.ok or verified.path is None:
        return verified.reason or "선택한 설치 파일에 접근할 수 없거나 손상되었습니다."
    try:
        raw = _authenticode(verified.path)
    except Exception as exc:  # noqa: BLE001
        raw = ("", "", str(exc), "")
    status = raw[0] if len(raw) > 0 else ""
    signer = raw[1] if len(raw) > 1 else ""
    message = raw[2] if len(raw) > 2 else ""
    chain = raw[3] if len(raw) > 3 else ""
    judgment = classify_signature(
        status,
        signer=signer,
        message=message,
        chain=chain,
        path_name=verified.path.name,
    )
    approval = installer_approval_problem(
        verified.path, signature_status=status, signer=signer
    )
    if approval:
        return approval
    if judgment.blocks_execution:
        if judgment.kind == "corrupt":
            return f"{verified.path.name} 서명이 손상되어 설치와 기존 제품 삭제를 중단합니다."
        if judgment.kind == "revoked":
            return f"{verified.path.name} 서명이 폐지되어 설치와 기존 제품 삭제를 중단합니다."
        if judgment.sectigo_related:
            return f"{verified.path.name}의 Sectigo 서명 신뢰 오류가 남아 설치와 기존 제품 삭제를 중단합니다."
        return f"{verified.path.name}의 서명 신뢰 오류가 확인되어 설치와 기존 제품 삭제를 중단합니다."
    try:
        from app.winproc import run_silent

        def _run(cmd: list[str]) -> tuple[int, str]:
            result = run_silent(cmd, timeout=20)
            out = (result.stdout or b"").decode("utf-8", errors="replace")
            err = (result.stderr or b"").decode("utf-8", errors="replace")
            return result.returncode, (out or err)

        body, failed = read_security_event_xml(_run)
    except Exception:  # noqa: BLE001
        return ""
    security = judge_security_block(body, query_failed=failed, path=verified.path)
    if security.block_evidence:
        return "선택한 파일이 보안 정책에 차단된 기록이 있습니다. 정책을 바꾸지 않으며 설치와 삭제를 중단합니다."
    return ""
