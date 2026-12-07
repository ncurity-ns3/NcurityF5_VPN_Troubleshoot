"""MSI / install failure analysis from Windows events and leftover markers."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.winproc import run_silent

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


def analyze_msi_failures(log: LogFn | None = None) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("MSI/설치 실패 관련 기록을 분석합니다…")
    lines = [
        "===== MSI 설치 실패 분석 =====",
        "※ 종료 코드·이벤트만 수집합니다. 자동으로 보안 기능을 끄지 않습니다.",
        "",
    ]

    # TEMP writable
    temp = Path(__import__("os").environ.get("TEMP", r"C:\Windows\Temp"))
    try:
        probe = temp / f"f5_vpn_temp_write_{int(time.time())}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        lines.append(f"TEMP 쓰기: 정상 ({temp})")
        _log("  TEMP 쓰기 정상")
    except OSError as exc:
        lines.append(f"TEMP 쓰기: 실패 ({temp}) — {exc}")
        _log("  TEMP 쓰기 실패")

    # Disk free on system drive
    try:
        import shutil

        usage = shutil.disk_usage("C:\\")
        free_gb = usage.free / (1024**3)
        lines.append(f"C: 여유 공간: {free_gb:.1f} GB")
        if free_gb < 2:
            lines.append("  → 여유 공간이 부족할 수 있습니다.")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"디스크 확인 실패: {exc}")

    # Windows Installer service
    try:
        r = run_silent(["sc", "query", "msiserver"], timeout=10)
        text = _decode(r.stdout)
        state = "RUNNING" if "RUNNING" in text else ("STOPPED" if "STOPPED" in text else "UNKNOWN")
        lines.append(f"Windows Installer 서비스: {state}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"msiserver 조회 실패: {exc}")

    # MsiInstaller events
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
        body = _decode(r.stdout)
        lines.append("")
        lines.append("--- MsiInstaller 최근 이벤트 ---")
        if not body.strip():
            lines.append("(관련 이벤트 없음 또는 조회 실패)")
        else:
            lines.append(body[:12000])
            for code in ("1603", "1618", "1619", "1622", "Return value 3"):
                if re.search(code, body, re.I):
                    lines.append(f"패턴 발견: {code}")
                    _log(f"  패턴: {code}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"MsiInstaller 이벤트 오류: {exc}")

    # Conflict leftovers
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
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    _log(f"저장: {path}")
    return path
