"""Time-window filtered Windows event collection with accurate local->UTC bounds and error classification."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir
from app.user_info import ISSUE_TIME_UNKNOWN, get_user_info
from app.winproc import run_silent

LogFn = Callable[[str], None]

CHANNELS = [
    ("Application", "Application"),
    ("System", "System"),
    ("Microsoft-Windows-CAPI2/Operational", "CAPI2"),
    ("Microsoft-Windows-Schannel/Operational", "Schannel"),
    ("Microsoft-Windows-DNS-Client/Operational", "DNS-Client"),
    ("Microsoft-Windows-CodeIntegrity/Operational", "CodeIntegrity"),
]

# Core channels: absence/failure is a real collection problem.
# Optional channels: missing/unsupported is environmental, not a hard failure.
CORE_CHANNEL_LABELS = frozenset({"Application", "System"})
OPTIONAL_CHANNEL_LABELS = frozenset({"CAPI2", "Schannel", "DNS-Client", "CodeIntegrity"})

_FALLBACK_RECENT_COUNT = 40
_SYSTEMTIME_RE = re.compile(
    r"SystemTime\s*=\s*['\"]?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)['\"]?",
    re.I,
)
_TEXT_DATE_RE = re.compile(
    r"Date:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)",
    re.I,
)


@dataclass
class ChannelQueryResult:
    channel: str
    label: str
    # ok | no_events | unsupported_channel | access_denied | failed
    status: str
    detail: str
    body: str = ""
    event_times_utc: list[str] = field(default_factory=list)
    in_range_count: int = 0
    out_of_range_count: int = 0


@dataclass
class EventFilterReport:
    path: Path
    mode: str  # "time_window" | "fallback_recent"
    requested_range: str
    actual_range: str
    channels: list[ChannelQueryResult] = field(default_factory=list)
    time_verify_note: str = ""

    @property
    def overall_status(self) -> str:
        """Return 'ok', 'partial', or 'failed'.

        Optional-channel absence (unsupported_channel) is not treated as a
        collection failure when core Application/System queries succeeded.
        """
        if not self.channels:
            return "failed"
        hard_fail = [c for c in self.channels if c.status in ("failed", "access_denied")]
        unsupported_core = [
            c
            for c in self.channels
            if c.status == "unsupported_channel" and c.label in CORE_CHANNEL_LABELS
        ]
        good = [c for c in self.channels if c.status in ("ok", "no_events")]
        optional_missing = [
            c
            for c in self.channels
            if c.status == "unsupported_channel" and c.label in OPTIONAL_CHANNEL_LABELS
        ]
        if hard_fail or unsupported_core:
            if not good:
                return "failed"
            return "partial"
        # Time-window mismatch (events outside requested UTC range) is partial
        if any(c.out_of_range_count > 0 for c in self.channels):
            return "partial"
        # Optional channel absence alone remains ok (recorded in channel details)
        _ = optional_missing
        return "ok"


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
    s = (raw or "").strip()
    if not s or s == ISSUE_TIME_UNKNOWN:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def build_utc_time_xpath(center_local: datetime, window_minutes: int) -> tuple[str, str, str]:
    """Convert local center ± window_minutes to UTC ISO-8601 and build start+end XPath."""
    if center_local.tzinfo is None:
        local_tz = datetime.now().astimezone().tzinfo
        center_aware = center_local.replace(tzinfo=local_tz)
    else:
        center_aware = center_local
    start_utc_dt = (center_aware - timedelta(minutes=window_minutes)).astimezone(timezone.utc)
    end_utc_dt = (center_aware + timedelta(minutes=window_minutes)).astimezone(timezone.utc)
    start_iso = start_utc_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    end_iso = end_utc_dt.strftime("%Y-%m-%dT%H:%M:%S.999Z")
    xpath = (
        f"*[System[TimeCreated[@SystemTime>='{start_iso}' "
        f"and @SystemTime<='{end_iso}']]]"
    )
    return xpath, start_iso, end_iso


def _parse_systemtime(raw: str) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def extract_event_system_times(body: str) -> list[str]:
    """Extract SystemTime values from wevtutil XML or text output."""
    times: list[str] = []
    for rx in (_SYSTEMTIME_RE, _TEXT_DATE_RE):
        for m in rx.finditer(body or ""):
            times.append(m.group(1))
    # Preserve order, unique
    return list(dict.fromkeys(times))


def verify_events_in_utc_range(
    event_times: list[str],
    start_iso: str,
    end_iso: str,
) -> tuple[int, int, list[str]]:
    """Return (in_range, out_of_range, sample_out_of_range_times)."""
    start_dt = _parse_systemtime(start_iso)
    end_dt = _parse_systemtime(end_iso)
    if start_dt is None or end_dt is None:
        return 0, 0, []
    in_range = 0
    out_range = 0
    samples: list[str] = []
    for raw in event_times:
        dt = _parse_systemtime(raw)
        if dt is None:
            continue
        if start_dt <= dt <= end_dt:
            in_range += 1
        else:
            out_range += 1
            if len(samples) < 5:
                samples.append(raw)
    return in_range, out_range, samples


def _classify_wevtutil_failure(returncode: int, stderr: str) -> tuple[str, str]:
    low = stderr.lower()
    if (
        returncode == 15007
        or "15007" in stderr
        or "could not be found" in low
        or "지정된 채널을 찾을 수 없" in stderr
        or "channel could not be found" in low
    ):
        return "unsupported_channel", f"채널 미지원/미활성 ({stderr.strip() or f'exit={returncode}'})"
    if (
        returncode == 5
        or "access is denied" in low
        or "액세스가 거부" in stderr
    ):
        return "access_denied", f"권한 부족 ({stderr.strip() or f'exit={returncode}'})"
    return "failed", f"조회 실패 (exit={returncode}: {stderr.strip() or '원인 미상'})"


def collect_filtered_events_detailed(
    window_minutes: int = 30,
    log: LogFn | None = None,
) -> EventFilterReport:
    def _log(m: str) -> None:
        if log:
            log(m)

    info = get_user_info()
    center = None if info.is_issue_time_unknown() else _parse_issue_time(info.issue_time)

    start_utc = ""
    end_utc = ""
    if center is not None:
        xpath, start_utc, end_utc = build_utc_time_xpath(center, window_minutes)
        local_start = (center - timedelta(minutes=window_minutes)).strftime("%Y-%m-%d %H:%M:%S")
        local_end = (center + timedelta(minutes=window_minutes)).strftime("%Y-%m-%d %H:%M:%S")
        mode = "time_window"
        requested_range = f"로컬 {local_start} ~ {local_end} (±{window_minutes}분)"
        actual_range = f"UTC {start_utc} ~ {end_utc} (로컬 {local_start} ~ {local_end})"
        _log(f"이슈 발생 시각 기준 이벤트 수집: {requested_range}")
        _log(f"  UTC 변환 쿼리 범위: {start_utc} ~ {end_utc}")
    else:
        xpath = ""
        mode = "fallback_recent"
        requested_range = (
            ISSUE_TIME_UNKNOWN if info.is_issue_time_unknown() else "미입력(이슈 시각 없음)"
        )
        actual_range = f"대체 수집: 각 채널 최근 {_FALLBACK_RECENT_COUNT}건 (시간 범위 제한 없음)"
        _log(f"이슈 발생 시각이 지정되지 않아 대체 수집을 수행합니다: {actual_range}")

    lines = [
        "===== 시간 기반 이벤트 필터 수집 =====",
        f"수집 방식       : {'지정 시간 범위 필터' if mode == 'time_window' else '최근 이벤트 대체 수집'}",
        f"요청 이슈 시각  : {requested_range}",
        f"실제 수집 범위  : {actual_range}",
        "",
    ]

    results: list[ChannelQueryResult] = []
    verify_notes: list[str] = []
    for channel, label in CHANNELS:
        # Prefer XML so SystemTime attributes are reliably present for verification
        cmd = ["wevtutil", "qe", channel]
        if xpath:
            cmd.append(f"/q:{xpath}")
        fmt = "xml" if mode == "time_window" else "text"
        cmd.extend([f"/c:{_FALLBACK_RECENT_COUNT}", f"/f:{fmt}", "/rd:true"])

        try:
            r = run_silent(cmd, timeout=35)
            body = _decode(r.stdout).strip()
            err = _decode(r.stderr).strip()
            if r.returncode != 0:
                st, detail = _classify_wevtutil_failure(r.returncode, err)
                res = ChannelQueryResult(channel=channel, label=label, status=st, detail=detail)
            elif not body:
                res = ChannelQueryResult(
                    channel=channel,
                    label=label,
                    status="no_events",
                    detail="지정 범위 내 해당 이벤트 없음 (조회 정상)",
                )
            else:
                times = extract_event_system_times(body)
                in_cnt = out_cnt = 0
                samples: list[str] = []
                detail = f"수집 완료 ({len(body)} chars"
                if mode == "time_window" and start_utc and end_utc:
                    in_cnt, out_cnt, samples = verify_events_in_utc_range(times, start_utc, end_utc)
                    detail += f", SystemTime in-range={in_cnt}, out-of-range={out_cnt}"
                    if out_cnt:
                        note = (
                            f"{label}: 요청 UTC 범위 밖 이벤트 {out_cnt}건 "
                            f"(예: {', '.join(samples)})"
                        )
                        verify_notes.append(note)
                        _log(f"  [시간검증] {note}")
                    elif times:
                        _log(f"  [시간검증] {label}: 수집 이벤트 SystemTime이 요청 UTC 범위와 일치")
                    elif not times:
                        verify_notes.append(f"{label}: SystemTime 필드를 추출하지 못함 (형식 확인 필요)")
                detail += ")"
                res = ChannelQueryResult(
                    channel=channel,
                    label=label,
                    status="ok",
                    detail=detail,
                    body=body[:12000],
                    event_times_utc=times[:20],
                    in_range_count=in_cnt,
                    out_of_range_count=out_cnt,
                )
        except Exception as exc:  # noqa: BLE001
            res = ChannelQueryResult(
                channel=channel,
                label=label,
                status="failed",
                detail=f"수집 예외: {exc}",
            )

        results.append(res)
        lines.append(f"--- {label} ({channel}) [{res.status}] ---")
        lines.append(f"상태: {res.detail}")
        if res.event_times_utc:
            lines.append("SystemTime 샘플: " + ", ".join(res.event_times_utc[:8]))
        if res.body:
            lines.append(res.body)
        lines.append("")
        _log(f"  {label}: [{res.status}] {res.detail}")

    time_verify_note = "; ".join(verify_notes) if verify_notes else (
        "요청 UTC 범위와 수집 이벤트 SystemTime 일치 확인" if mode == "time_window" else "대체 수집(시간 검증 해당 없음)"
    )
    lines.insert(4, f"시간 검증       : {time_verify_note}")
    lines.insert(5, "")

    out = troubleshoot_dir() / "04_Windows_Logs"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"filtered_events_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    _log(f"저장: {path}")

    return EventFilterReport(
        path=path,
        mode=mode,
        requested_range=requested_range,
        actual_range=actual_range,
        channels=results,
        time_verify_note=time_verify_note,
    )


def collect_filtered_events(
    window_minutes: int = 30,
    log: LogFn | None = None,
) -> Path:
    """Backward-compatible wrapper returning saved file path."""
    return collect_filtered_events_detailed(window_minutes=window_minutes, log=log).path
