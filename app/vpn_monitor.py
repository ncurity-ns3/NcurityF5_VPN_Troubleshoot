"""Timed VPN connection monitoring (adapter / process / server reachability)."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.health import VPN_ADAPTER_NAME, _vpn_adapter_ok
from app.paths import troubleshoot_dir
from app.resolve import resolve_vpn_fqdn
from app.winproc import run_silent

LogFn = Callable[[str], None]

_pending_seconds = 180
_pending_interval = 8
_cancel = False


@dataclass
class MonitorSample:
    ts: str
    adapter_ok: bool
    process_ok: bool
    server_tcp_ms: float | None
    note: str = ""


@dataclass
class MonitorResult:
    samples: list[MonitorSample] = field(default_factory=list)
    disconnects: int = 0
    path: str = ""


def set_monitor_options(seconds: int = 180, interval: int = 8) -> None:
    global _pending_seconds, _pending_interval, _cancel
    _pending_seconds = max(30, min(seconds, 1800))
    _pending_interval = max(5, min(interval, 60))
    _cancel = False


def request_monitor_cancel() -> None:
    global _cancel
    _cancel = True


def _f5_process_running() -> bool:
    try:
        r = run_silent(["tasklist", "/FI", "IMAGENAME eq f5fpclientW.exe"], timeout=10)
        text = (r.stdout or b"").decode("cp949", errors="replace")
        return "f5fpclientW.exe" in text.lower()
    except Exception:  # noqa: BLE001
        return False


def _tcp_ms(host: str, port: int = 443, timeout: float = 5.0) -> float | None:
    if not host:
        return None
    try:
        t0 = time.perf_counter()
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - t0) * 1000
    except Exception:  # noqa: BLE001
        return None


def run_monitor(log: LogFn | None = None) -> MonitorResult:
    def _log(m: str) -> None:
        if log:
            log(m)

    global _cancel
    _cancel = False
    seconds = _pending_seconds
    interval = _pending_interval
    fqdn, _src = resolve_vpn_fqdn()
    host = fqdn or ""
    _log(f"VPN 모니터링 시작 ({seconds}초, 간격 {interval}초)")
    if host:
        _log(f"서버 대상: {host}:443")
    else:
        _log("VPN 도메인이 없어 서버 TCP 측정은 건너뜁니다.")

    result = MonitorResult()
    prev_ok: bool | None = None
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _cancel:
            _log("모니터링이 중지되었습니다.")
            break
        adapter_ok, _ = _vpn_adapter_ok()
        proc_ok = _f5_process_running()
        tcp = _tcp_ms(host) if host else None
        connected = adapter_ok and (proc_ok or adapter_ok)
        note = ""
        if prev_ok is True and not connected:
            result.disconnects += 1
            note = "연결 중단 감지"
            _log(f"[ERROR] {note}")
        elif prev_ok is False and connected:
            note = "재연결 감지"
            _log(f"[INFO] {note}")
        ts = time.strftime("%H:%M:%S")
        tcp_s = f"{tcp:.0f}ms" if tcp is not None else "실패/미측정"
        _log(
            f"[{ts}] adapter={'OK' if adapter_ok else 'NO'} "
            f"proc={'OK' if proc_ok else 'NO'} server={tcp_s}"
        )
        result.samples.append(
            MonitorSample(
                ts=time.strftime("%Y-%m-%d %H:%M:%S"),
                adapter_ok=adapter_ok,
                process_ok=proc_ok,
                server_tcp_ms=tcp,
                note=note,
            )
        )
        prev_ok = connected
        # sleep in small chunks so cancel reacts
        end = time.monotonic() + interval
        while time.monotonic() < end:
            if _cancel or time.monotonic() >= deadline:
                break
            time.sleep(0.5)

    out = troubleshoot_dir() / "02_Network"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"vpn_monitor_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    lines = [
        "===== VPN 연결 모니터링 =====",
        f"duration_sec={seconds} interval={interval} host={host or '(none)'}",
        f"disconnects={result.disconnects} samples={len(result.samples)}",
        "",
    ]
    for s in result.samples:
        tcp = f"{s.server_tcp_ms:.0f}ms" if s.server_tcp_ms is not None else "-"
        lines.append(
            f"{s.ts}\tadapter={s.adapter_ok}\tproc={s.process_ok}\ttcp={tcp}\t{s.note}"
        )
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    result.path = str(path)
    _log(f"저장: {path}")
    _log(f"연결 중단 감지: {result.disconnects}회")
    return result
