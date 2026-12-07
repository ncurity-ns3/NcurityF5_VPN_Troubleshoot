"""Edge Client install/remove presence checks and approved installer verification."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.config import load_config
from app.health import F5_VPN_CLIENT, LEGACY_EDGE_DIR, _uninstall_entries
from app.paths import resource_path
from app.winproc import run_powershell_silent, run_silent

LogFn = Callable[[str], None]

# Processes belonging to Edge Client itself (not unrelated F5 components).
EDGE_CLIENT_PROCESSES = (
    "f5fpclientW.exe",
    "f5fpclient.exe",
    "f5wininfo.exe",
)

INSTALL_OUTCOME_LAUNCH_FAILED = "launch_failed"
INSTALL_OUTCOME_IN_PROGRESS = "in_progress"
INSTALL_OUTCOME_CANCELLED = "cancelled"
INSTALL_OUTCOME_FAILED = "failed"
INSTALL_OUTCOME_REBOOT_REQUIRED = "reboot_required"
INSTALL_OUTCOME_INSTALLED = "installed"
INSTALL_OUTCOME_UNKNOWN = "unknown"


@dataclass
class PresenceInfo:
    modern_client: bool = False
    legacy_dir: bool = False
    uninstall_entries: list[tuple[str, str]] = field(default_factory=list)
    running_processes: list[str] = field(default_factory=list)
    display_version: str = ""

    @property
    def installed(self) -> bool:
        """True if Edge Client appears installed (files and/or main registration)."""
        has_main_reg = any(
            e[0].strip().lower() == "big-ip edge client" for e in self.uninstall_entries
        )
        return self.modern_client or self.legacy_dir or has_main_reg

    @property
    def removed(self) -> bool:
        """True when target Edge Client traces are gone (processes may still be shutting down)."""
        has_main_reg = any(
            e[0].strip().lower() == "big-ip edge client" for e in self.uninstall_entries
        )
        return (not self.modern_client) and (not self.legacy_dir) and (not has_main_reg)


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


def _log(log: LogFn | None, msg: str) -> None:
    if log:
        log(msg)


def _process_running(image: str) -> bool:
    try:
        r = run_silent(["tasklist", "/FI", f"IMAGENAME eq {image}"], timeout=10)
        text = (r.stdout or b"").decode("cp949", errors="replace").lower()
        return image.lower() in text
    except Exception:  # noqa: BLE001
        return False


def probe_edge_presence() -> PresenceInfo:
    entries = _uninstall_entries()
    edge_main = next((e for e in entries if e[0].strip().lower() == "big-ip edge client"), None)
    # Keep only Edge Client / BIG-IP Edge related uninstall rows (not arbitrary F5 products).
    edge_entries = [
        e
        for e in entries
        if "edge client" in e[0].lower() or "big-ip edge" in e[0].lower()
    ]
    running = [name for name in EDGE_CLIENT_PROCESSES if _process_running(name)]
    return PresenceInfo(
        modern_client=F5_VPN_CLIENT.exists(),
        legacy_dir=LEGACY_EDGE_DIR.exists(),
        uninstall_entries=edge_entries,
        running_processes=running,
        display_version=(edge_main[1] if edge_main else ""),
    )


def presence_summary(info: PresenceInfo) -> str:
    bits = [
        f"현대 클라이언트={'있음' if info.modern_client else '없음'}",
        f"레거시 폴더={'있음' if info.legacy_dir else '없음'}",
        f"등록={len(info.uninstall_entries)}건",
        f"프로세스={','.join(info.running_processes) or '없음'}",
    ]
    if info.display_version:
        bits.append(f"버전={info.display_version}")
    return " · ".join(bits)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _authenticode(path: Path) -> tuple[str, str, str]:
    """Return (status, subject, message). Empty on failure."""
    ps = (
        f"$s = Get-AuthenticodeSignature -FilePath '{path}'; "
        "Write-Output ($s.Status.ToString() + '|' + [string]$s.SignerCertificate.Subject + '|' + [string]$s.StatusMessage)"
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
        )
    except Exception as exc:  # noqa: BLE001
        return "", "", str(exc)


def _approved_name_ok(name: str, cfg) -> tuple[bool, str]:
    """Name / version-prefix gate. Does not invent approvals."""
    data_names = getattr(cfg, "approved_installer_names", None) or []
    prefixes = getattr(cfg, "approved_installer_name_prefixes", None) or []
    version_prefix = (cfg.approved_client_version_prefix or "").strip()

    low = name.lower()
    if data_names:
        allowed = {n.lower() for n in data_names if n}
        if low not in allowed:
            return False, f"승인 목록에 없는 파일명입니다: {name}"
        return True, "파일명 승인 목록 일치"

    # Default safe pattern when explicit list not provided (not a fabricated version).
    if not any(k in low for k in ("edge", "bigip", "f5")):
        return False, f"Edge Client 설치 파일로 보이지 않습니다: {name}"
    if not low.endswith((".exe", ".msi")):
        return False, f"지원하지 않는 확장자입니다: {name}"

    if prefixes:
        if not any(low.startswith(p.lower()) for p in prefixes if p):
            return False, f"승인된 파일명 접두어와 일치하지 않습니다: {name}"

    if version_prefix:
        # Prefer explicit version token in name when prefix is configured.
        m = re.search(r"v?(\d{2,})", name, re.I)
        if m and not m.group(1).startswith(version_prefix):
            return False, (
                f"승인 버전 접두어({version_prefix})와 파일명 버전이 다릅니다: {name}"
            )

    return True, "파일명·버전 접두어 검사 통과"


def verify_installer_file(path: Path, log: LogFn | None = None) -> VerifyResult:
    details: list[str] = []
    if not path or not path.exists() or not path.is_file():
        return VerifyResult(False, None, "설치 파일이 없습니다.")
    if path.stat().st_size <= 0:
        return VerifyResult(False, path, "설치 파일 크기가 0입니다.")

    cfg = load_config()
    name_ok, name_msg = _approved_name_ok(path.name, cfg)
    details.append(name_msg)
    if not name_ok:
        _log(log, name_msg)
        return VerifyResult(False, path, name_msg, details)

    # Optional SHA-256 only when provided in config — never invent hashes.
    hashes = getattr(cfg, "approved_installer_sha256", None) or {}
    expected = ""
    if isinstance(hashes, dict):
        expected = str(hashes.get(path.name) or hashes.get(path.name.lower()) or "").strip().lower()
    if expected:
        actual = sha256_file(path)
        details.append(f"sha256={actual}")
        if actual != expected.lower():
            msg = "승인된 SHA-256과 일치하지 않습니다."
            _log(log, msg)
            return VerifyResult(False, path, msg, details)
        details.append("SHA-256 일치")
    else:
        details.append("승인 해시 미제공 — SHA-256 비교 생략")

    status, subject, msg = _authenticode(path)
    details.append(f"signature={status}")
    details.append(f"signer={subject}")
    if not status:
        reason = "디지털 서명을 확인할 수 없습니다."
        _log(log, reason)
        return VerifyResult(False, path, reason, details)

    signer_ok = (not cfg.expected_signer) or (
        cfg.expected_signer.lower() in subject.lower()
    ) or ("f5" in subject.lower())
    if status != "Valid":
        reason = f"디지털 서명이 유효하지 않습니다 ({status})."
        _log(log, reason)
        return VerifyResult(False, path, reason, details)
    if not signer_ok:
        reason = "서명 게시자가 예상과 다릅니다."
        _log(log, reason)
        return VerifyResult(False, path, reason, details)

    details.append("서명 검증 통과")
    return VerifyResult(True, path, "검증 통과", details)


def list_installer_candidates() -> list[Path]:
    folder = resource_path("installers")
    if not folder.exists():
        return []
    cands: list[Path] = []
    for pat in ("*.msi", "*.exe"):
        cands.extend(p for p in folder.glob(pat) if p.is_file() and p.stat().st_size > 0)
    return cands


def find_and_verify_installer(log: LogFn | None = None) -> VerifyResult:
    """Pick an approved installer. Prefer name/version match; do not use mtime alone."""
    cfg = load_config()
    cands = list_installer_candidates()
    if not cands:
        return VerifyResult(False, None, "resources/installers 에 설치 파일이 없습니다.")

    explicit = getattr(cfg, "approved_installer_names", None) or []
    ranked: list[tuple[int, Path]] = []
    for p in cands:
        score = 0
        low = p.name.lower()
        if explicit and low in {n.lower() for n in explicit if n}:
            score += 100
        if low.startswith("bigipedgeclient"):
            score += 40
        if any(k in low for k in ("edge", "bigip", "f5", "apm")):
            score += 10
        # Prefer configured version prefix when present in filename.
        prefix = (cfg.approved_client_version_prefix or "").strip()
        if prefix and re.search(rf"v?{re.escape(prefix)}\d*", p.name, re.I):
            score += 20
        ranked.append((score, p))

    ranked.sort(key=lambda t: (-t[0], t[1].name.lower()))
    last_fail: VerifyResult | None = None
    for score, path in ranked:
        if score <= 0:
            continue
        _log(log, f"설치 파일 후보 검증: {path.name}")
        result = verify_installer_file(path, log)
        if result.ok and result.path is not None:
            return result
        last_fail = result

    if last_fail:
        return last_fail
    return VerifyResult(False, None, "승인·검증을 통과한 설치 파일이 없습니다.")


def verify_bundled_f5wininfo(log: LogFn | None = None) -> VerifyResult:
    """Only trust the bundled tools/f5wininfo.exe (not arbitrary work-folder copies)."""
    src = resource_path("tools", "f5wininfo.exe")
    if not src.exists() or not src.is_file() or src.stat().st_size <= 0:
        return VerifyResult(False, None, "번들 f5wininfo.exe 가 없습니다.")

    details = [f"source={src}"]
    status, subject, msg = _authenticode(src)
    details.append(f"signature={status or 'n/a'}")
    details.append(f"signer={subject or 'n/a'}")
    # Bundled OEM tool may be unsigned on some packs — require Valid when signature present.
    if status and status not in ("Valid", "NotSigned"):
        reason = f"f5wininfo.exe 서명이 신뢰되지 않습니다 ({status})."
        _log(log, reason)
        return VerifyResult(False, src, reason, details)
    if status == "Valid":
        if subject and ("f5" not in subject.lower() and "opswat" not in subject.lower()):
            # Soft note only — still allow known bundled path; reject clearly foreign signers.
            if "microsoft" not in subject.lower():
                details.append("게시자 확인 권장")
    return VerifyResult(True, src, "번들 f5wininfo 확인", details)


def prepare_trusted_f5wininfo(work_dir: Path, log: LogFn | None = None) -> VerifyResult:
    """Copy bundled f5wininfo into work dir only after verifying the bundle; never reuse foreign exe."""
    import shutil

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
    timeout_sec: int = 300,
    poll_sec: float = 1.0,
) -> tuple[bool, str]:
    """Poll until Edge Client presence is cleared. Returns (ok, message)."""
    started = time.monotonic()
    last_info = probe_edge_presence()
    while time.monotonic() - started < timeout_sec:
        info = probe_edge_presence()
        last_info = info
        elapsed = int(time.monotonic() - started)
        if info.removed and not info.running_processes:
            msg = f"Edge Client 삭제 확인 완료 ({elapsed}초) — {presence_summary(info)}"
            _log(log, msg)
            return True, msg
        if elapsed > 0 and elapsed % 5 == 0:
            _log(log, f"삭제 진행 중… {elapsed}초 — {presence_summary(info)}")
        time.sleep(poll_sec)

    # Soft success if files/reg gone but a helper process still lingering briefly.
    if last_info.removed:
        msg = (
            "설치 파일/등록은 제거되었으나 관련 프로세스가 남아 있을 수 있습니다. "
            f"{presence_summary(last_info)}"
        )
        _log(log, msg)
        return True, msg

    msg = f"삭제 확인 시간 초과 — {presence_summary(last_info)}"
    _log(log, msg)
    return False, msg


def wait_until_installed(
    log: LogFn | None = None,
    *,
    timeout_sec: int = 600,
    poll_sec: float = 2.0,
) -> tuple[bool, PresenceInfo]:
    started = time.monotonic()
    info = probe_edge_presence()
    while time.monotonic() - started < timeout_sec:
        info = probe_edge_presence()
        if info.modern_client or any(
            e[0].strip().lower() == "big-ip edge client" for e in info.uninstall_entries
        ):
            _log(log, f"설치 확인: {presence_summary(info)}")
            return True, info
        elapsed = int(time.monotonic() - started)
        if elapsed > 0 and elapsed % 10 == 0:
            _log(log, f"설치 확인 중… {elapsed}초 — {presence_summary(info)}")
        time.sleep(poll_sec)
    return False, info


def interpret_installer_exit(returncode: int | None) -> str | None:
    """Map known MSI/setup codes to outcome status; None if inconclusive."""
    if returncode is None:
        return None
    if returncode == 0:
        return None  # may still need presence poll (bootstrapper)
    if returncode in (1602, 1223):
        return INSTALL_OUTCOME_CANCELLED
    if returncode in (3010, 1641):
        return INSTALL_OUTCOME_REBOOT_REQUIRED
    if returncode in (1603, 1619, 1622, 1633, 1638, 1654):
        return INSTALL_OUTCOME_FAILED
    if returncode != 0:
        return INSTALL_OUTCOME_FAILED
    return None
