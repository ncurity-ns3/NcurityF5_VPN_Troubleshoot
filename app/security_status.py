"""Collect Windows security / filter status (read-only — never disable products)."""

from __future__ import annotations

import winreg
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.winproc import run_powershell_silent, run_silent

LogFn = Callable[[str], None]


@dataclass
class SecurityCollectReport:
    path: Path
    succeeded: int = 0
    failed: list[str] = field(default_factory=list)

    @property
    def status_code(self) -> str:
        if self.succeeded > 0 and not self.failed:
            return "ok"
        if self.succeeded > 0 and self.failed:
            return "partial"
        return "failed"


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def collect_security_status_detailed(log: LogFn | None = None) -> SecurityCollectReport:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("Windows 보안·필터 상태를 수집합니다 (설정 변경 없음)…")
    lines: list[str] = [
        "===== Windows 보안 상태 (수집 전용) =====",
        "※ 보안 제품을 비활성화하지 않습니다. 설치·활성 여부만 기록합니다.",
        "",
    ]
    succeeded = 0
    failed: list[str] = []

    # 1. AntiVirusProduct
    try:
        r = run_powershell_silent(
            "Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct "
            "-ErrorAction SilentlyContinue | "
            "Select-Object displayName, productState | Format-List | Out-String -Width 200",
            timeout=40,
        )
        text = _decode(r.stdout).strip()
        lines.append("--- AntiVirusProduct ---")
        if r.returncode != 0:
            err = _decode(r.stderr).strip() or f"exit={r.returncode}"
            lines.append(f"(조회 실패: {err})")
            failed.append(f"AntiVirusProduct({err})")
        else:
            lines.append(text or "(등록된 백신 제품 없음)")
            succeeded += 1
        lines.append("")
        _log("  백신 제품 목록 수집")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"AntiVirusProduct 오류: {exc}")
        lines.append("")
        failed.append(f"AntiVirusProduct({exc})")

    # 2. Windows Firewall
    try:
        r = run_silent(["netsh", "advfirewall", "show", "allprofiles"], timeout=20)
        body = _decode(r.stdout).strip()
        lines.append("--- Windows Firewall ---")
        if r.returncode != 0 or not body:
            err = _decode(r.stderr).strip() or f"exit={r.returncode}"
            lines.append(f"(조회 실패: {err})")
            failed.append(f"Firewall({err})")
        else:
            lines.append(body)
            succeeded += 1
        lines.append("")
        _log("  방화벽 프로파일 수집")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"Firewall 오류: {exc}")
        lines.append("")
        failed.append(f"Firewall({exc})")

    # 3. Core Isolation / Memory Integrity
    hvci = "확인 불가"
    try:
        key = r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            val, _ = winreg.QueryValueEx(k, "Enabled")
            hvci = "On" if int(val) == 1 else "Off"
            succeeded += 1
    except OSError:
        hvci = "레지스트리 없음/접근 불가"
    lines.append(f"Memory Integrity (HVCI): {hvci}")
    lines.append("")
    _log(f"  Memory Integrity: {hvci}")

    # 4. Network interfaces
    for label, cmd in (
        ("네트워크 인터페이스", ["netsh", "interface", "show", "interface"]),
        ("IPv4 interfaces", ["netsh", "int", "ipv4", "show", "interfaces"]),
    ):
        try:
            r = run_silent(cmd, timeout=15)
            body = _decode(r.stdout).strip()
            lines.append(f"--- {label} ---")
            if r.returncode != 0 or not body:
                err = _decode(r.stderr).strip() or f"exit={r.returncode}"
                lines.append(f"(조회 실패: {err})")
                failed.append(f"{label}({err})")
            else:
                lines.append(body)
                succeeded += 1
            lines.append("")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"{label} 오류: {exc}")
            lines.append("")
            failed.append(f"{label}({exc})")

    # 5. CodeIntegrity / Defender recent events
    for channel, label in (
        ("Microsoft-Windows-CodeIntegrity/Operational", "CodeIntegrity"),
        ("Microsoft-Windows-Windows Defender/Operational", "Windows Defender"),
    ):
        try:
            r = run_silent(
                ["wevtutil", "qe", channel, "/c:20", "/f:text", "/rd:true"],
                timeout=30,
            )
            body = _decode(r.stdout).strip()
            err = _decode(r.stderr).strip()
            lines.append(f"--- {label} (최근 20건) ---")
            if r.returncode != 0:
                lines.append(f"(채널 미지원 또는 조회 실패: {err or f'exit={r.returncode}'})")
                failed.append(f"{label}(exit={r.returncode})")
            elif not body:
                lines.append("(최근 20건 범위 내 이벤트 없음 — 정상)")
                succeeded += 1
            else:
                lines.append(body[:8000])
                succeeded += 1
            lines.append("")
            _log(f"  {label} 이벤트 수집")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"{label} 오류: {exc}")
            lines.append("")
            failed.append(f"{label}({exc})")

    out = troubleshoot_dir() / "01_System"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "security_status.txt"
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    _log(f"저장: {path}")
    return SecurityCollectReport(path=path, succeeded=succeeded, failed=failed)


def collect_security_status(log: LogFn | None = None) -> Path:
    return collect_security_status_detailed(log).path
