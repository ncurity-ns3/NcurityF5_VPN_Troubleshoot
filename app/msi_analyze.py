"""MSI / install failure analysis from Windows events and leftover markers."""

from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]


@dataclass
class MsiAnalysisReport:
    path: Path
    succeeded: int = 0
    failed: list[str] = field(default_factory=list)
    patterns_found: list[str] = field(default_factory=list)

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


def analyze_msi_failures_detailed(log: LogFn | None = None) -> MsiAnalysisReport:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("MSI/설치 실패 관련 기록을 분석합니다…")
    lines = [
        "===== MSI 설치 실패 분석 =====",
        "※ 종료 코드·이벤트만 수집합니다. 자동으로 보안 기능을 끄지 않습니다.",
        "",
    ]
    succeeded = 0
    failed: list[str] = []
    patterns_found: list[str] = []

    # 1. TEMP writable
    temp = Path(os.environ.get("TEMP", r"C:\Windows\Temp"))
    try:
        probe = temp / f"f5_vpn_temp_write_{int(time.time())}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        lines.append(f"TEMP 쓰기: 정상 ({temp})")
        _log("  TEMP 쓰기 정상")
        succeeded += 1
    except OSError as exc:
        lines.append(f"TEMP 쓰기: 실패 ({temp}) — {exc}")
        _log("  TEMP 쓰기 실패")
        failed.append(f"TEMP 쓰기 실패({exc})")

    # 2. Disk free on system drive
    try:
        usage = shutil.disk_usage("C:\\")
        free_gb = usage.free / (1024**3)
        lines.append(f"C: 여유 공간: {free_gb:.1f} GB")
        if free_gb < 2:
            lines.append("  → 여유 공간이 부족할 수 있습니다.")
        succeeded += 1
    except Exception as exc:  # noqa: BLE001
        lines.append(f"디스크 확인 실패: {exc}")
        failed.append(f"디스크 확인({exc})")

    # 3. Windows Installer service
    try:
        r = run_silent(["sc", "query", "msiserver"], timeout=10)
        text = _decode(r.stdout)
        if r.returncode != 0:
            lines.append(f"Windows Installer 서비스 조회 실패 (exit={r.returncode})")
            failed.append(f"msiserver(exit={r.returncode})")
        else:
            state = "RUNNING" if "RUNNING" in text else ("STOPPED" if "STOPPED" in text else "UNKNOWN")
            lines.append(f"Windows Installer 서비스: {state}")
            succeeded += 1
    except Exception as exc:  # noqa: BLE001
        lines.append(f"msiserver 조회 실패: {exc}")
        failed.append(f"msiserver({exc})")

    # 4. MsiInstaller events
    try:
        r = run_silent(
            [
                "wevtutil",
                "qe",
                "Application",
                "/q:*[System[Provider[@Name='MsiInstaller']]]",
                "/c:40",
                "/f:text",
                "/rd:true",
            ],
            timeout=45,
        )
        body = _decode(r.stdout).strip()
        err = _decode(r.stderr).strip()
        lines.append("")
        lines.append("--- MsiInstaller 최근 이벤트 ---")
        if r.returncode != 0:
            lines.append(f"(조회 실패: exit={r.returncode} {err})")
            failed.append(f"MsiInstaller 이벤트(exit={r.returncode})")
        elif not body:
            lines.append("(최근 MsiInstaller 이벤트 없음 — 조회 정상)")
            succeeded += 1
        else:
            lines.append(body[:12000])
            succeeded += 1
            for code in ("1603", "1618", "1619", "1622", "Return value 3"):
                if re.search(code, body, re.I):
                    lines.append(f"패턴 발견: {code}")
                    patterns_found.append(code)
                    _log(f"  패턴: {code}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"MsiInstaller 이벤트 오류: {exc}")
        failed.append(f"MsiInstaller({exc})")

    # 5. Conflict leftovers
    downloaded = Path(r"C:\Windows\Downloaded Program Files")
    try:
        conflicts = list(downloaded.glob("Conflict.*"))
        lines.append("")
        lines.append(f"Downloaded Program Files Conflict.*: {len(conflicts)}개")
        for c in conflicts[:15]:
            lines.append(f"  - {c.name}")
    except OSError:
        pass

    out = troubleshoot_dir() / "01_System"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "msi_install_analysis.txt"
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    _log(f"저장: {path}")
    return MsiAnalysisReport(
        path=path,
        succeeded=succeeded,
        failed=failed,
        patterns_found=patterns_found,
    )


def analyze_msi_failures(log: LogFn | None = None) -> Path:
    return analyze_msi_failures_detailed(log).path
