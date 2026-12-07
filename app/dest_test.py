"""Destination reachability tests (DNS / TCP / optional HTTPS). ICMP is informational only."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

from app.paths import troubleshoot_dir

LogFn = Callable[[str], None]

PRESETS = {
    "HTTPS": 443,
    "HTTP": 80,
    "RDP": 3389,
    "SMB": 445,
}


@dataclass
class DestTestResult:
    host: str
    port: int
    dns_ok: bool
    dns_detail: str
    tcp_ok: bool
    tcp_detail: str
    https_ok: bool | None = None
    https_detail: str = ""
    notes: list[str] = field(default_factory=list)


def test_destination(
    host: str,
    port: int,
    *,
    do_https: bool = False,
    log: LogFn | None = None,
) -> DestTestResult:
    def _log(m: str) -> None:
        if log:
            log(m)

    host = host.strip()
    _log(f"목적지 통신 테스트: {host}:{port}")
    notes: list[str] = [
        "ICMP(Ping) 실패만으로 통신 장애를 확정하지 마세요. 방화벽에서 ICMP를 막을 수 있습니다."
    ]

    dns_ok = False
    dns_detail = ""
    resolved: list[str] = []
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        resolved = sorted({i[4][0] for i in infos})
        dns_ok = True
        dns_detail = f"성공 → {', '.join(resolved[:4])}"
        _log(f"  DNS: {dns_detail}")
    except Exception as exc:  # noqa: BLE001
        dns_detail = f"실패 ({exc})"
        _log(f"  DNS: {dns_detail}")
        notes.append("DNS 이름 해석 실패 — 내부/공인 DNS 및 suffix를 확인하세요.")

    tcp_ok = False
    tcp_detail = ""
    target_ip = resolved[0] if resolved else host
    try:
        t0 = time.perf_counter()
        with socket.create_connection((target_ip, port), timeout=8) as sock:
            elapsed = (time.perf_counter() - t0) * 1000
            tcp_ok = True
            tcp_detail = f"성공 ({elapsed:.0f} ms) via {target_ip}"
            _log(f"  TCP {port}: {tcp_detail}")
            sock.close()
    except Exception as exc:  # noqa: BLE001
        tcp_detail = f"실패 ({exc})"
        _log(f"  TCP {port}: {tcp_detail}")
        if dns_ok:
            notes.append("DNS는 성공했으나 TCP 연결 실패 — 경로/방화벽/서비스 포트를 확인하세요.")

    https_ok: bool | None = None
    https_detail = ""
    if do_https and port in (443, 8443):
        url = f"https://{host}/"
        try:
            req = Request(url, method="GET", headers={"User-Agent": "F5-VPN-Troubleshoot/1.5"})
            with urlopen(req, timeout=10) as resp:  # noqa: S310
                https_ok = True
                https_detail = f"HTTP {resp.status}"
                _log(f"  HTTPS: {https_detail}")
        except Exception as exc:  # noqa: BLE001
            https_ok = False
            https_detail = f"실패 ({exc})"
            _log(f"  HTTPS: {https_detail}")
            notes.append("TCP는 열릴 수 있으나 HTTPS 응답 실패 — 인증서/앱 오류 가능.")

    return DestTestResult(
        host=host,
        port=port,
        dns_ok=dns_ok,
        dns_detail=dns_detail,
        tcp_ok=tcp_ok,
        tcp_detail=tcp_detail,
        https_ok=https_ok,
        https_detail=https_detail,
        notes=notes,
    )


def write_dest_report(result: DestTestResult, log: LogFn | None = None) -> Path:
    base = troubleshoot_dir() / "02_Network"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"dest_test_{result.host.replace(':', '_')}_{result.port}.txt"
    lines = [
        "===== 목적지 통신 테스트 =====",
        f"Host: {result.host}",
        f"Port: {result.port}",
        f"DNS: {result.dns_detail}",
        f"TCP: {result.tcp_detail}",
    ]
    if result.https_ok is not None:
        lines.append(f"HTTPS: {result.https_detail}")
    lines.append("")
    lines.append("Notes:")
    lines.extend(f"· {n}" for n in result.notes)
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    if log:
        log(f"저장: {path}")
    return path


# Session values set by UI before running action
_pending_host = ""
_pending_port = 443
_pending_https = True


def set_pending_destination(host: str, port: int, do_https: bool = False) -> None:
    global _pending_host, _pending_port, _pending_https
    _pending_host = host
    _pending_port = port
    _pending_https = do_https


def run_pending_destination(log: LogFn) -> tuple[bool, str]:
    if not _pending_host.strip():
        log("목적지 호스트가 없습니다. 도구에서 대상을 입력해 주세요.")
        return False, "no host"
    result = test_destination(
        _pending_host,
        _pending_port,
        do_https=_pending_https,
        log=log,
    )
    write_dest_report(result, log)
    ok = result.dns_ok and result.tcp_ok
    return ok, result.tcp_detail
