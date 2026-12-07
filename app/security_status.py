"""Collect Windows security / filter status (read-only — never disable products)."""

from __future__ import annotations

import winreg
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.winproc import run_silent, run_powershell_silent

LogFn = Callable[[str], None]


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def collect_security_status(log: LogFn | None = None) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("Windows 보안·필터 상태를 수집합니다 (설정 변경 없음)…")
    lines: list[str] = [
        "===== Windows 보안 상태 (수집 전용) =====",
        "※ 보안 제품을 비활성화하지 않습니다. 설치·활성 여부만 기록합니다.",
        "",
    ]

    # Defender / Security Center via WMI-ish PowerShell (hidden)
    try:
        r = run_powershell_silent(
            "Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct "
            "-ErrorAction SilentlyContinue | "
            "Select-Object displayName, productState | Format-List | Out-String -Width 200",
            timeout=40,
        )
        text = _decode(r.stdout).strip() or "(백신 제품 정보를 가져오지 못했습니다)"
        lines.append("--- AntiVirusProduct ---")
        lines.append(text)
        lines.append("")
        _log("  백신 제품 목록 수집")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"AntiVirusProduct 오류: {exc}")
        lines.append("")

    try:
        r = run_silent(["netsh", "advfirewall", "show", "allprofiles"], timeout=20)
        lines.append("--- Windows Firewall ---")
        lines.append(_decode(r.stdout).strip() or "(없음)")
        lines.append("")
        _log("  방화벽 프로파일 수집")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"Firewall 오류: {exc}")
        lines.append("")

    # Core Isolation / Memory Integrity
    hvci = "확인 불가"
    try:
        key = r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            val, _ = winreg.QueryValueEx(k, "Enabled")
            hvci = "On" if int(val) == 1 else "Off"
    except OSError:
        hvci = "레지스트리 없음/접근 불가"
    lines.append(f"Memory Integrity (HVCI): {hvci}")
    lines.append("")
    _log(f"  Memory Integrity: {hvci}")

    # Other VPN adapters (hint)
    try:
        r = run_silent(["netsh", "interface", "show", "interface"], timeout=15)
        text = _decode(r.stdout)
        lines.append("--- 네트워크 인터페이스 ---")
        lines.append(text.strip())
        lines.append("")
    except Exception:  # noqa: BLE001
        pass

    # NDIS filter drivers (best-effort)
    try:
        r = run_silent(["netsh", "int", "ipv4", "show", "interfaces"], timeout=15)
        lines.append("--- IPv4 interfaces ---")
        lines.append(_decode(r.stdout).strip())
        lines.append("")
    except Exception:  # noqa: BLE001
        pass

    # CodeIntegrity / Defender recent events (text extract, limited)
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
            lines.append(f"--- {label} (최근 20건) ---")
            if r.returncode != 0 or not body:
                lines.append("(채널 없음 또는 수집 실패 — 결과에 명시)")
            else:
                lines.append(body[:8000])
            lines.append("")
            _log(f"  {label} 이벤트 수집")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"{label} 오류: {exc}")
            lines.append("")

    out = troubleshoot_dir() / "01_System"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "security_status.txt"
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    _log(f"저장: {path}")
    return path
