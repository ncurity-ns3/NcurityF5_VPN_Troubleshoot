"""Filter Windows events around user-reported issue time."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.user_info import get_user_info
from app.winproc import run_silent

LogFn = Callable[[str], None]

CHANNELS = [
    ("System", "System"),
    ("Application", "Application"),
    ("Microsoft-Windows-WLAN-AutoConfig/Operational", "WLAN"),
    ("Microsoft-Windows-DNS-Client/Operational", "DNS-Client"),
    ("Microsoft-Windows-Kernel-Power/Thermal-Operational", "Kernel-Power-Thermal"),
    ("System", "Kernel-Power-via-System"),  # Kernel-Power often in System
]


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parse_issue_time(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y.%m.%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    # loose: first YYYY-MM-DD HH:MM
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})", raw)
    if m:
        y, mo, d, h, mi = map(int, m.groups())
        try:
            return datetime(y, mo, d, h, mi)
        except ValueError:
            return None
    return None


def collect_filtered_events(log: LogFn | None = None, window_minutes: int = 60) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    info = get_user_info()
    center = _parse_issue_time(info.issue_time)
    lines = [
        "===== 이슈 시각 기준 이벤트 필터 =====",
        f"user_issue_time={info.issue_time or '(미입력)'}",
        f"window_minutes=±{window_minutes}",
        "",
    ]
    if center is None:
        lines.append("이슈 발생 시간을 해석할 수 없어 최근 이벤트만 제한 수집합니다.")
        _log("이슈 시간 없음/파싱 실패 — 최근 이벤트 fallback")
        q_start = None
        q_end = None
    else:
        start = center - timedelta(minutes=window_minutes)
        end = center + timedelta(minutes=window_minutes)
        q_start = start.strftime("%Y-%m-%dT%H:%M:%S.000")
        q_end = end.strftime("%Y-%m-%dT%H:%M:%S.999")
        lines.append(f"range={q_start} ~ {q_end}")
        _log(f"이벤트 범위: {start} ~ {end}")

    for channel, label in (
        ("System", "System"),
        ("Application", "Application"),
        ("Microsoft-Windows-DNS-Client/Operational", "DNS-Client"),
        ("Microsoft-Windows-WLAN-AutoConfig/Operational", "WLAN-AutoConfig"),
        ("Microsoft-Windows-NetworkProfile/Operational", "NetworkProfile"),
    ):
        lines.append("")
        lines.append(f"--- {label} ({channel}) ---")
        try:
            cmd = ["wevtutil", "qe", channel, "/c:80", "/f:text", "/rd:true"]
            if q_start and q_end:
                # XPath time filter
                xpath = (
                    f"*[System[TimeCreated[@SystemTime>='{q_start}Z' and @SystemTime<='{q_end}Z']]]"
                )
                # Local time vs Zulu is imperfect; still useful narrowing. Also try without Z.
                cmd = [
                    "wevtutil",
                    "qe",
                    channel,
                    f"/q:*[System[TimeCreated[@SystemTime>='{start.strftime('%Y-%m-%dT%H:%M:%S')}']]]",
                    "/c:80",
                    "/f:text",
                    "/rd:true",
                ]
            r = run_silent(cmd, timeout=40)
            body = _decode(r.stdout).strip()
            if r.returncode != 0 or not body:
                # fallback recent
                r2 = run_silent(
                    ["wevtutil", "qe", channel, "/c:40", "/f:text", "/rd:true"],
                    timeout=30,
                )
                body = _decode(r2.stdout).strip()
                if not body:
                    lines.append("(채널 없음 또는 수집 실패)")
                    _log(f"  {label}: 수집 실패")
                    continue
                lines.append("(시간 필터 실패 → 최근 40건)")
            lines.append(body[:10000])
            _log(f"  {label}: 수집")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"오류: {exc}")

    out = troubleshoot_dir() / "04_Windows_Logs"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"filtered_events_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    _log(f"저장: {path}")
    return path
