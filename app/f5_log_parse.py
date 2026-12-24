"""Context-aware F5 / MSI / cert log analyzer (separates normal logs, historical entries, and self-generated files)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from app.paths import troubleshoot_dir

LogFn = Callable[[str], None]


@dataclass
class LogHit:
    pattern_id: str
    title: str
    snippet: str
    source: str
    check_focus: str
    action_hint: str
    reference: str = ""
    # error | info
    severity: str = "error"
    # current | historical | unknown_time
    relevance: str = "unknown_time"
    log_time: str = ""


@dataclass
class LogAnalysisReport:
    hits: list[LogHit] = field(default_factory=list)
    scanned_files: list[str] = field(default_factory=list)
    excluded_files: list[str] = field(default_factory=list)
    failed_files: list[tuple[str, str]] = field(default_factory=list)

    @property
    def error_hits(self) -> list[LogHit]:
        return [h for h in self.hits if h.severity == "error"]

    @property
    def info_hits(self) -> list[LogHit]:
        return [h for h in self.hits if h.severity != "error"]


# Self-generated tool outputs and dev test logs that MUST NOT be re-analyzed as F5 source logs
_EXCLUDED_DIR_NAMES = frozenset(
    {
        "00_summary",
        "01_system",
        "02_network",
        "04_events",
        "04_windows_logs",
        "05_comparison",
        "06_recovery",
        "backups",
        "eventlogs",
        "f5_vpn_troubleshoot_devtests",
    }
)
_EXCLUDED_NAME_PREFIXES = (
    "f5_log_analysis",
    "diagnosis_",
    "user_info",
    "reinstall_debug",
    "dest_test_",
    "vpn_monitor_",
    "filtered_events_",
    "console_log_",
    "snapshot_",
    "comparison",
    "net_backup_before_reset_",
    "component_versions",
    "health_check",
    "security_status",
    "msi_install_analysis",
    "endpoint_inspection",
    "browser_vpn_detail",
    "f5_components",
    "pre_remove_logs_",
)
_EXCLUDED_EXACT_NAMES = frozenset(
    {
        "health_check.txt",
        "reliability.txt",
        "security_status.txt",
        "msi_install_analysis.txt",
        "endpoint_inspection_detail.txt",
        "browser_vpn_detail.txt",
        "f5_components.txt",
        "f5_components_detail.txt",
        "f5win_troubleshoot_result.txt",
        "component_versions.txt",
        "component_versions.json",
    }
)
_F5_SOURCE_NAME_PREFIXES = (
    "f5_report_",
    "f5report",
    "f5win",
    "tunnelserver",
    "f5epi",
)


def _exclusion_reason(path: Path) -> str | None:
    """Return human-readable exclusion reason, or None if the file may be analyzed."""
    name_low = path.name.lower()
    for p in path.parents:
        low = p.name.lower()
        if low in _EXCLUDED_DIR_NAMES:
            return f"{path.name} (폴더 제외: {p.name})"
        if low.startswith("pre_remove_logs_"):
            return f"{path.name} (과거 백업 폴더 제외)"
        if low == "backups":
            return f"{path.name} (Backups 제외)"
    if name_low in _EXCLUDED_EXACT_NAMES:
        return f"{path.name} (자체 생성 결과 파일)"
    if name_low.endswith("_clientinfo.txt"):
        return f"{path.name} (환경정보 수집 결과)"
    for pref in _EXCLUDED_NAME_PREFIXES:
        if name_low.startswith(pref):
            return f"{path.name} (자체 생성/비원본 접두사: {pref}*)"
    if name_low.endswith(".txt"):
        if not any(name_low.startswith(p) for p in _F5_SOURCE_NAME_PREFIXES):
            if "f5" not in name_low and "tunnel" not in name_low and "vpn" not in name_low:
                return f"{path.name} (원본 F5 로그로 보이지 않는 txt)"
    return None


def _is_excluded_file(path: Path) -> bool:
    return _exclusion_reason(path) is not None


def _looks_like_f5_source(path: Path) -> bool:
    name_low = path.name.lower()
    if name_low.startswith("f5_report_") and name_low.endswith((".html", ".htm")):
        return True
    if name_low.endswith((".html", ".htm", ".log", ".txt")):
        if any(name_low.startswith(p) for p in _F5_SOURCE_NAME_PREFIXES):
            return True
        if "f5" in name_low or "tunnel" in name_low:
            return True
    return False


# Normal benign lines that must NEVER be flagged as error hits
_BENIGN_LINE_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "tunnel_ready_fail": [
        re.compile(r"tunnelserver\s+is\s+ready", re.I),
        re.compile(r"ready_check.*\b(ok|ready|success|succeeded|passed)\b", re.I),
    ],
}

# Tuple: (id, regex, title, focus, hint, ref, severity)
PATTERNS: list[tuple[str, str, str, str, str, str, str]] = [
    (
        "tunnel_init",
        r"Failed to initialize local Tunnel Server",
        "Tunnel Server 초기화 실패",
        "Tunnel Server 구성 요소 및 서비스",
        "설치 상태·구성 요소 버전·서비스를 확인하세요.",
        "https://my.f5.com/manage/s/article/K75542506",
        "error",
    ),
    (
        "cfg_download",
        r"Failed to download configuration",
        "구성 다운로드 실패",
        "터널 설정 다운로드, 보안 프로그램",
        "네트워크·보안 소프트웨어 간섭 여부를 확인하세요.",
        "",
        "error",
    ),
    (
        "tunnel_ready_fail",
        r"TUNNEL_SERVER_READY_CHECK[^\n]{0,160}(fail|error|timeout|not\s+ready|unable|denied|0x[0-9a-f]+)",
        "Tunnel Server Ready Check 실패/지연",
        "Tunnel Server 응답 및 초기화",
        "Tunnel Server 프로세스·서비스 및 초기화 오류 문맥을 확인하세요.",
        "",
        "error",
    ),
    (
        "cert_chain",
        r"0x800B010A",
        "코드 서명 인증서 체인 문제 가능",
        "코드 서명 인증서 체인",
        "배포 패키지 서명 및 Sectigo 루트/중간 인증서 상태를 점검하세요.",
        "",
        "error",
    ),
    (
        "untrusted_root",
        r"0x800B0109",
        "신뢰되지 않는 루트 인증서 가능",
        "루트 인증서 저장소",
        "루트 인증서 및 배포 패키지 서명을 확인하세요.",
        "",
        "error",
    ),
    (
        "ras_720",
        r"(Error\s*720|오류\s*720)",
        "RAS / WAN Miniport 오류 가능 (720)",
        "RAS, WAN Miniport, 네트워크 Binding",
        "Miniport 상태와 RAS 서비스를 확인하세요.",
        "",
        "error",
    ),
    (
        "msi_1603",
        r"(Error\s*1603|오류\s*1603|return\s+value\s+3)",
        "MSI 설치 실패 (1603)",
        "MSI 설치 로그",
        "설치 권한·디스크·TEMP·다른 설치 작업 여부를 확인하세요.",
        "",
        "error",
    ),
    (
        "msi_1618",
        r"(Error\s*1618|오류\s*1618)",
        "다른 MSI 설치 진행 중 가능 (1618)",
        "Windows Installer 동시 작업",
        "진행 중인 설치/업데이트가 없는지 확인하세요.",
        "",
        "error",
    ),
    (
        "access_denied",
        r"Access Denied",
        "Access Denied (참고)",
        "권한, Endpoint Inspection, 정책",
        "실제 실패 문맥인지 확인하세요. 정상 로그의 일반 점검 문구일 수 있습니다.",
        "",
        "info",
    ),
    (
        "conn_reset",
        r"Connection reset",
        "Connection reset (참고)",
        "네트워크 순단 / 연결 종료",
        "네트워크 변경·절전·서버 측 세션 종료 가능성을 함께 확인하세요.",
        "",
        "info",
    ),
    (
        "dns_timeout",
        r"DNS timeout",
        "DNS timeout (참고)",
        "DNS Server / DNS Relay",
        "DNS 서버·Relay·응답 지연을 확인하세요.",
        "",
        "info",
    ),
]

_TS_RE = re.compile(
    r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?)"
)


def _extract_timestamp(text: str) -> tuple[str, datetime | None]:
    m = _TS_RE.search(text)
    if not m:
        return "", None
    raw = m.group(1).replace("/", "-").replace(".", "-").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return raw, datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return raw, None


def _classify_relevance(log_dt: datetime | None, issue_dt: datetime | None) -> str:
    if log_dt is None:
        return "unknown_time"
    if issue_dt is not None:
        diff = abs(log_dt - issue_dt)
        return "current" if diff <= timedelta(hours=24) else "historical"
    # Without explicit issue time, treat entries older than 7 days as historical
    return "historical" if (datetime.now() - log_dt) > timedelta(days=7) else "current"


def _is_read_problem(note: str) -> bool:
    """A log that could not be read, unlike a file that was left out on purpose."""
    return note.startswith(("탐색 실패:", "항목 확인 실패:")) or "(stat 실패:" in note or note.endswith("(크기 초과)")


def _discover_log_files(roots: list[Path]) -> tuple[list[Path], list[str]]:
    """Discover original F5 logs only — prune Backups/pre_remove/stamp dirs before descent."""
    from app.collect_fs import is_link_or_junction, iter_files_safe

    included: list[Path] = []
    excluded: list[str] = []
    seen: set[Path] = set()
    content_fingerprints: set[tuple[int, str]] = set()

    for base in roots:
        if not base.exists():
            continue
        if is_link_or_junction(base):
            excluded.append(f"{base.name} (링크/정션 루트)")
            continue

        files, walk_skips = iter_files_safe(
            base,
            max_depth=6,
            file_predicate=lambda p: p.suffix.lower() in (".html", ".htm", ".log", ".txt"),
        )
        for s in walk_skips:
            # A read problem is always kept, so it is not mistaken for "no log files".
            if len(excluded) < 80 or _is_read_problem(s):
                excluded.append(s)

        for f in files:
            try:
                rf = f.resolve()
            except OSError:
                rf = f
            if rf in seen:
                excluded.append(f"{f.name} (동일 경로 중복)")
                continue
            seen.add(rf)

            reason = _exclusion_reason(f)
            if reason:
                excluded.append(reason)
                continue

            try:
                sz = f.stat().st_size
                if sz >= 80_000_000:
                    excluded.append(f"{f.name} (크기 초과)")
                    continue
                fp = (sz, f.name.lower())
                if fp in content_fingerprints:
                    excluded.append(f"{f.name} (동일 파일명·크기 중복 분석 방지)")
                    continue
                content_fingerprints.add(fp)
            except OSError as exc:
                excluded.append(f"{f.name} (stat 실패: {exc})")
                continue

            if not _looks_like_f5_source(f):
                if f.suffix.lower() == ".txt" and "f5" not in f.name.lower():
                    excluded.append(f"{f.name} (원본 F5 로그 아님)")
                    continue

            included.append(f)

    included.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    preferred = [p for p in included if p.name.lower().startswith("f5_report_")]
    others = [p for p in included if p not in preferred]
    return (preferred + others)[:40], excluded


def can_skip_optional_analysis(root: Path) -> bool:
    """True when there is no F5 log to analyze and the search itself had no problem."""
    files, excluded = _discover_log_files([root])
    return not files and not any(_is_read_problem(item) for item in excluded)


def _resolve_issue_datetime() -> datetime | None:
    try:
        from app.event_filter import _parse_issue_time
        from app.user_info import get_user_info

        return _parse_issue_time(get_user_info().issue_time)
    except Exception:  # noqa: BLE001
        return None


def analyze_logs_detailed(
    log: LogFn | None = None,
    search_roots: list[Path] | None = None,
    *,
    issue_time: datetime | None = None,
) -> LogAnalysisReport:
    def _log(m: str) -> None:
        if log:
            log(m)

    roots = search_roots or [troubleshoot_dir()]
    issue_dt = issue_time if issue_time is not None else _resolve_issue_datetime()
    report = LogAnalysisReport()
    _log("F5 원본 로그에서 오류 패턴 및 문맥을 분석합니다…")

    target_files, excluded = _discover_log_files(roots)
    report.excluded_files = excluded
    _log(f"  분석 대상 파일: {len(target_files)}개 / 자체 결과·테스트 제외 파일: {len(excluded)}개")

    seen: set[str] = set()
    for path in target_files:
        text = ""
        read_ok = False
        last_err = ""
        for enc in ("utf-8", "cp949", "utf-16"):
            try:
                text = path.read_text(encoding=enc, errors="strict")
                read_ok = True
                break
            except (UnicodeDecodeError, OSError) as exc:
                last_err = str(exc)
        if not read_ok:
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
                read_ok = True
            except OSError as exc:
                report.failed_files.append((path.name, str(exc) or last_err))
                _log(f"  파일 읽기 실패: {path.name} ({exc})")
                continue

        report.scanned_files.append(path.name)
        if not text:
            continue

        lines = text.splitlines()
        for idx, line in enumerate(lines):
            for pid, regex, title, focus, hint, ref, base_sev in PATTERNS:
                if not re.search(regex, line, re.I):
                    continue
                # Filter out known benign status lines
                benign_list = _BENIGN_LINE_PATTERNS.get(pid, [])
                if any(b.search(line) for b in benign_list):
                    continue

                ts_raw, log_dt = _extract_timestamp(line)
                key = f"{pid}:{path.name}:{ts_raw or idx}"
                if key in seen:
                    continue
                seen.add(key)
                from app.user_info import redact_sensitive_text

                # Keep only the matching line so adjacent cookie or session lines are not copied.
                ctx_text = redact_sensitive_text(re.sub(r"\s+", " ", line).strip())
                relevance = _classify_relevance(log_dt, issue_dt)
                # Historical hits are downgraded to info so past resolved errors aren't misread as active failures
                eff_sev = "info" if relevance == "historical" else base_sev

                report.hits.append(
                    LogHit(
                        pattern_id=pid,
                        title=title,
                        snippet=ctx_text[:300],
                        source=path.name,
                        check_focus=focus,
                        action_hint=hint,
                        reference=ref,
                        severity=eff_sev,
                        relevance=relevance,
                        log_time=ts_raw,
                    )
                )
                sev_lbl = "오류패턴" if eff_sev == "error" else "참고"
                rel_lbl = {
                    "current": "현재이슈인접",
                    "historical": "이전기록",
                    "unknown_time": "시각미확인",
                }[relevance]
                _log(f"  [{sev_lbl}/{rel_lbl}] {title} ({path.name})")

    if not target_files:
        _log("  분석할 F5 원본 로그 파일이 없습니다. 먼저 F5 로그를 수집해 주세요.")
    elif not report.error_hits and not report.info_hits:
        _log("  등록된 오류 패턴은 발견되지 않았습니다. (패턴 미검출이 실제 장애 부재를 의미하지는 않습니다.)")
    return report


def analyze_logs(log: LogFn | None = None, search_roots: list[Path] | None = None) -> list[LogHit]:
    """Backward-compatible wrapper returning hit list."""
    return analyze_logs_detailed(log, search_roots=search_roots).hits


def write_log_analysis(
    data: LogAnalysisReport | list[LogHit],
    log: LogFn | None = None,
) -> Path:
    if isinstance(data, LogAnalysisReport):
        report = data
    else:
        report = LogAnalysisReport(hits=list(data))

    base = troubleshoot_dir() / "03_F5"
    base.mkdir(parents=True, exist_ok=True)
    path = base / "f5_log_analysis.txt"
    lines = [
        "===== F5 로그 자동 분석 =====",
        "※ 로그 문구만으로 원인을 확정하지 마세요. 발생 시각·문맥·관련 로그를 함께 확인하세요.",
        "※ 알려진 오류 패턴이 발견되지 않았더라도 실제 장애가 없다고 단정할 수 없습니다.",
        "",
        f"분석 대상 파일: {len(report.scanned_files)}개",
        f"제외된 자체 결과/테스트 파일: {len(report.excluded_files)}개",
        f"읽기 실패 파일: {len(report.failed_files)}개",
        f"확인된 오류 패턴: {len(report.error_hits)}건 / 참고 정보: {len(report.info_hits)}건",
        "",
    ]
    if report.scanned_files:
        lines.append("분석 파일 목록: " + ", ".join(report.scanned_files[:20]))
    if report.excluded_files:
        lines.append("제외 파일 목록(일부): " + ", ".join(report.excluded_files[:20]))
    if report.failed_files:
        lines.append("읽기 실패 파일:")
        for fname, err in report.failed_files:
            lines.append(f"  - {fname}: {err}")
    lines.append("")

    if report.error_hits:
        lines.append("----- 확인된 오류 패턴 -----")
        for h in report.error_hits:
            lines.append(f"[{h.title}] ({h.relevance}{f' · {h.log_time}' if h.log_time else ''})")
            lines.append(f"  출처: {h.source}")
            lines.append(f"  문맥: {h.snippet}")
            lines.append(f"  확인 대상: {h.check_focus}")
            lines.append(f"  권장: {h.action_hint}")
            if h.reference:
                lines.append(f"  참고: {h.reference}")
            lines.append("")

    if report.info_hits:
        lines.append("----- 참고 정보 (이전 기록 / 일반 주의 패턴) -----")
        for h in report.info_hits:
            lines.append(f"[{h.title}] ({h.relevance}{f' · {h.log_time}' if h.log_time else ''})")
            lines.append(f"  출처: {h.source}")
            lines.append(f"  문맥: {h.snippet}")
            lines.append(f"  참고 안내: {h.action_hint}")
            lines.append("")

    if not report.scanned_files:
        lines.append("읽을 수 있는 F5 원본 로그가 없어 오류를 분석하지 못했습니다.")
    elif not report.error_hits and not report.info_hits:
        lines.append("발견된 알려진 오류 패턴이 없습니다. (장애가 없음을 단정하지 않으며 원본 로그 확인 권장)")

    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    if log:
        log(f"저장: {path}")
    return path
