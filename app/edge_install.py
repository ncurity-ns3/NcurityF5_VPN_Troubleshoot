"""Edge Client install/remove presence checks and approved installer verification."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import time
import winreg
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.config import load_config
from app.health import (
    COMPONENT_EXES,
    F5_VPN_CLIENT,
    LEGACY_EDGE_DIR,
    _service_info,
    _uninstall_entries,
)
from app.paths import resource_path, troubleshoot_dir
from app.winproc import run_powershell_silent, run_silent

LogFn = Callable[[str], None]

# Processes belonging to Edge Client itself (not unrelated F5 products).
EDGE_CLIENT_PROCESSES = (
    "f5fpclientW.exe",
    "f5fpclient.exe",
    "f5wininfo.exe",
)

# msiexec command-line tokens that mean an active install/uninstall transaction.
_MSI_BUSY_TOKENS = (
    "/i",
    "/x",
    "/package",
    "/uninstall",
    "/quiet",
    "/passive",
    "/qb",
    "/qn",
    "f5",
    "edge",
    "big-ip",
    "bigip",
)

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


def _msiexec_busy() -> tuple[bool, str]:
    """Detect active Windows Installer transaction. Never kills msiexec."""
    # Installer InProgress key
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\InProgress",
        ):
            return True, "Installer\\InProgress 키 존재"
    except FileNotFoundError:
        pass
    except OSError:
        pass

    # msiexec with active install/uninstall command line
    try:
        r = run_silent(
            [
                "wmic",
                "process",
                "where",
                "name='msiexec.exe'",
                "get",
                "CommandLine,ProcessId",
                "/FORMAT:LIST",
            ],
            timeout=20,
        )
        text = (r.stdout or b"").decode("cp949", errors="replace")
        if not text.strip():
            return False, "msiexec 없음"
        blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
        busy_lines: list[str] = []
        for block in blocks:
            low = block.lower()
            if "commandline=" not in low:
                continue
            # Service host msiexec with no args / embedding only is often idle.
            if any(tok in low for tok in _MSI_BUSY_TOKENS):
                # Exclude pure "/V" service style if no install tokens beyond name
                busy_lines.append(block.replace("\n", " ").strip()[:180])
        if busy_lines:
            return True, f"활성 msiexec {len(busy_lines)}개"
        return False, "msiexec는 있으나 활성 트랜잭션 아님"
    except Exception as exc:  # noqa: BLE001
        # Fallback: if any msiexec exists after our remove, treat cautiously as busy
        if _process_running("msiexec.exe"):
            return True, f"msiexec 확인 실패(보수적 대기): {exc}"
        return False, f"msiexec 확인 실패(유휴로 간주): {exc}"


def wait_windows_installer_idle(
    log: LogFn | None = None,
    *,
    timeout_sec: int = 900,
    poll_sec: float = 2.0,
) -> tuple[bool, str]:
    """Wait until Windows Installer is idle. Does not force-kill msiexec."""
    t0 = log_step(log, "Windows Installer 작업 종료 대기")
    started = time.monotonic()
    last = ""
    while time.monotonic() - started < timeout_sec:
        busy, detail = _msiexec_busy()
        if detail != last:
            _log(log, f"  [{_now()}] Installer 상태: {detail}")
            last = detail
        if not busy:
            # Require two consecutive idle samples to avoid racing nested MSI.
            time.sleep(poll_sec)
            busy2, detail2 = _msiexec_busy()
            if not busy2:
                msg = f"Windows Installer 유휴 확인 ({detail2})"
                log_step_done(log, "Windows Installer 작업 종료 대기", t0, msg)
                return True, msg
        elapsed = int(time.monotonic() - started)
        if elapsed > 0 and elapsed % 15 == 0:
            _log(log, f"  삭제/설치 MSI 대기 중… {elapsed}초 — {detail}")
        time.sleep(poll_sec)
    msg = f"Windows Installer 유휴 대기 시간 초과 ({timeout_sec}s) — 마지막: {last}"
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


def reboot_pending() -> tuple[bool, str]:
    reasons: list[str] = []
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager",
        ) as key:
            try:
                val, _ = winreg.QueryValueEx(key, "PendingFileRenameOperations")
                if val:
                    reasons.append("PendingFileRenameOperations")
            except OSError:
                pass
    except OSError:
        pass
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
        ):
            reasons.append("WindowsUpdate\\RebootRequired")
    except OSError:
        pass
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
        ):
            reasons.append("CBS\\RebootPending")
    except OSError:
        pass
    if reasons:
        return True, ", ".join(reasons)
    return False, ""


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


def preserve_logs_before_remove(log: LogFn | None = None) -> Path | None:
    """Copy existing F5-related logs aside before /r wipe."""
    t0 = log_step(log, "삭제 전 로그 보존")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = troubleshoot_dir() / "03_F5" / f"pre_remove_logs_{stamp}"
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _log(log, f"  보존 폴더 생성 실패: {exc}")
        return None

    sources: list[Path] = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "F5 Networks",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "F5 Networks",
        troubleshoot_dir() / "03_F5",
    ]
    # Also common user profile LocalAppData\F5 Networks for other users is skipped
    # (requires enumeration privileges); keep best-effort for current context.
    copied = 0
    for src in sources:
        if not src.exists():
            continue
        try:
            target = dest / src.name
            if src.is_file():
                shutil.copy2(src, target)
                copied += 1
            else:
                # Avoid copying our own growing dest tree
                if dest in src.parents or src == dest:
                    continue
                shutil.copytree(src, target, dirs_exist_ok=True)
                copied += 1
        except OSError as exc:
            _log(log, f"  보존 실패 {src}: {exc}")
    log_step_done(log, "삭제 전 로그 보존", t0, f"{copied}개 경로 → {dest}")
    return dest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _authenticode(path: Path) -> tuple[str, str, str]:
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
    data_names = getattr(cfg, "approved_installer_names", None) or []
    prefixes = getattr(cfg, "approved_installer_name_prefixes", None) or []
    version_prefix = (cfg.approved_client_version_prefix or "").strip()

    low = name.lower()
    if data_names:
        allowed = {n.lower() for n in data_names if n}
        if low not in allowed:
            return False, f"승인 목록에 없는 파일명입니다: {name}"
        return True, "파일명 승인 목록 일치"

    if not any(k in low for k in ("edge", "bigip", "f5")):
        return False, f"Edge Client 설치 파일로 보이지 않습니다: {name}"
    if not low.endswith((".exe", ".msi")):
        return False, f"지원하지 않는 확장자입니다: {name}"

    if prefixes:
        if not any(low.startswith(p.lower()) for p in prefixes if p):
            return False, f"승인된 파일명 접두어와 일치하지 않습니다: {name}"

    if version_prefix:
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
    src = resource_path("tools", "f5wininfo.exe")
    if not src.exists() or not src.is_file() or src.stat().st_size <= 0:
        return VerifyResult(False, None, "번들 f5wininfo.exe 가 없습니다.")

    details = [f"source={src}"]
    status, subject, msg = _authenticode(src)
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
        # Prefer waiting for MSI idle between polls
        busy, detail = _msiexec_busy()
        if busy:
            elapsed = int(time.monotonic() - started)
            if elapsed % 15 == 0:
                _log(log, f"  설치 MSI 진행 중… {elapsed}초 — {detail}")
            time.sleep(poll_sec)
            continue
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
