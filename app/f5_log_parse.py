"""Extract known F5 / MSI / cert error patterns from collected logs (hints only)."""

from __future__ import annotations

import re
from dataclasses import dataclass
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


PATTERNS: list[tuple[str, str, str, str, str, str]] = [
    # id, regex, title, focus, hint, ref
    (
        "tunnel_init",
        r"Failed to initialize local Tunnel Server",
        "Tunnel Server 초기화 실패",
        "Tunnel Server 구성 요소 및 서비스",
        "설치 상태·구성 요소 버전·서비스를 확인하세요.",
        "https://my.f5.com/manage/s/article/K75542506",
    ),
    (
        "cfg_download",
        r"Failed to download configuration",
        "구성 다운로드 실패",
        "터널 설정 다운로드, 보안 프로그램",
        "네트워크·보안 소프트웨어 간섭 여부를 확인하세요.",
        "",
    ),
    (
        "tunnel_ready",
        r"TUNNEL_SERVER_READY_CHECK",
        "Tunnel Server Ready Check",
        "Tunnel Server 응답 및 초기화",
        "Tunnel Server 프로세스/서비스 상태를 확인하세요.",
        "",
    ),
    (
        "cert_chain",
        r"0x800B010A",
        "코드 서명 인증서 체인 문제 가능",
        "코드 서명 인증서 체인",
        "Sectigo 루트/중간 인증서 상태를 점검하세요. 로그만으로 확정하지 마세요.",
        "",
    ),
    (
        "untrusted_root",
        r"0x800B0109",
        "신뢰되지 않는 루트 인증서 가능",
        "루트 인증서 저장소",
        "루트 인증서 및 배포 패키지 서명을 확인하세요.",
        "",
    ),
    (
        "ras_720",
        r"(Error\s*720|오류\s*720)",
        "RAS / WAN Miniport 오류 가능 (720)",
        "RAS, WAN Miniport, 네트워크 Binding",
        "Miniport 상태와 RAS 서비스를 확인하세요.",
        "",
    ),
    (
        "msi_1603",
        r"(Error\s*1603|오류\s*1603)",
        "MSI 설치 실패 (1603)",
        "MSI 설치 로그",
        "설치 권한·디스크·TEMP·다른 설치 작업 여부를 확인하세요.",
        "",
    ),
    (
        "msi_1618",
        r"(Error\s*1618|오류\s*1618)",
        "다른 MSI 설치 진행 중 가능 (1618)",
        "Windows Installer 동시 작업",
        "진행 중인 설치/업데이트가 없는지 확인하세요.",
        "",
    ),
    (
        "access_denied",
        r"Access Denied",
        "Access Denied",
        "권한, Endpoint Inspection, 정책",
        "관리자 권한·Endpoint 정책·보안 프로그램을 확인하세요. 확정 단정 금지.",
        "",
    ),
    (
        "conn_reset",
        r"Connection reset",
        "Connection reset",
        "네트워크 순단 / 연결 종료",
        "네트워크 변경·절전·서버 측 세션 종료 가능성을 함께 보세요.",
        "",
    ),
    (
        "dns_timeout",
        r"DNS timeout",
        "DNS timeout",
        "DNS Server / DNS Relay",
        "DNS 서버·Relay·응답 지연을 확인하세요.",
        "",
    ),
]


def _iter_log_files(base: Path) -> list[Path]:
    files: list[Path] = []
    if not base.exists():
        return files
    for pat in ("*.html", "*.htm", "*.log", "*.txt"):
        files.extend(base.rglob(pat))
    # Prefer F5 report / client logs
    files = [f for f in files if f.is_file() and f.stat().st_size < 80_000_000]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:40]


def analyze_logs(log: LogFn | None = None, search_roots: list[Path] | None = None) -> list[LogHit]:
    def _log(m: str) -> None:
        if log:
            log(m)

    roots = search_roots or [troubleshoot_dir()]
    hits: list[LogHit] = []
    seen: set[str] = set()
    _log("F5/관련 로그에서 알려진 오류 패턴을 검색합니다…")

    for root in roots:
        for path in _iter_log_files(root):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                try:
                    text = path.read_text(encoding="cp949", errors="ignore")
                except OSError:
                    continue
            if not text:
                continue
            for pid, regex, title, focus, hint, ref in PATTERNS:
                key = f"{pid}:{path.name}"
                if key in seen:
                    continue
                m = re.search(regex, text, re.I)
                if not m:
                    continue
                seen.add(key)
                start = max(0, m.start() - 80)
                end = min(len(text), m.end() + 120)
                snippet = re.sub(r"\s+", " ", text[start:end]).strip()
                hits.append(
                    LogHit(
                        pattern_id=pid,
                        title=title,
                        snippet=snippet[:300],
                        source=path.name,
                        check_focus=focus,
                        action_hint=hint,
                        reference=ref,
                    )
                )
                _log(f"  발견: {title} ({path.name})")

    if not hits:
        _log("  등록된 주요 오류 패턴은 찾지 못했습니다.")
    return hits


def write_log_analysis(hits: list[LogHit], log: LogFn | None = None) -> Path:
    base = troubleshoot_dir() / "03_F5"
    base.mkdir(parents=True, exist_ok=True)
    path = base / "f5_log_analysis.txt"
    lines = [
        "===== F5 로그 자동 분석 =====",
        "※ 로그 문구만으로 원인을 확정하지 마세요. 발생 시각·관련 로그를 함께 확인하세요.",
        "",
        f"검사 결과: {len(hits)}건",
        "",
    ]
    for h in hits:
        lines.append(f"[{h.title}]")
        lines.append(f"  출처: {h.source}")
        lines.append(f"  발췌: {h.snippet}")
        lines.append(f"  확인 대상: {h.check_focus}")
        lines.append(f"  권장: {h.action_hint}")
        if h.reference:
            lines.append(f"  참고: {h.reference}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    if log:
        log(f"저장: {path}")
    return path
