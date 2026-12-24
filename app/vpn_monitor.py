"""Timed VPN connection monitoring with separated process, adapter, tunnel, server, and internal probes."""

from __future__ import annotations

import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.config import load_config
from app.paths import troubleshoot_dir
from app.resolve import resolve_vpn_fqdn
from app.vpn_tunnel_detect import TunnelProbeResult, probe_f5_tunnel
from app.winproc import run_silent

LogFn = Callable[[str], None]

_pending_seconds = 180
_pending_interval = 8
_pending_internal_host = ""
_pending_internal_port = 443
_cancel = False

_F5_PROCESS_NAMES = ("f5fpclientw.exe", "f5vpn.exe", "f5fpc.exe")


@dataclass
class MonitorSample:
    ts: str
    adapter_installed: bool | None
    adapter_connected: bool | None
    adapter_ip: str
    process_ok: bool | None
    server_tcp_ms: float | None
    internal_dest_ok: bool | None = None
    internal_dest_detail: str = ""
    # connected | disconnected | unknown
    tunnel_state: str = "unknown"
    note: str = ""

    # Backward-compatible alias
    @property
    def adapter_ok(self) -> bool:
        return bool(self.adapter_connected)


@dataclass
class MonitorResult:
    samples: list[MonitorSample] = field(default_factory=list)
    disconnects: int = 0
    reconnects: int = 0
    check_errors: int = 0
    cancelled: bool = False
    # started_connected | started_disconnected | started_unknown
    initial_state: str = "started_unknown"
    path: str = ""


def set_monitor_options(
    seconds: int = 180,
    interval: int = 8,
    internal_host: str = "",
    internal_port: int = 443,
) -> None:
    global _pending_seconds, _pending_interval, _pending_internal_host, _pending_internal_port, _cancel
    _pending_seconds = max(30, min(seconds, 1800))
    _pending_interval = max(5, min(interval, 60))
    _pending_internal_host = (internal_host or "").strip()
    _pending_internal_port = max(1, min(int(internal_port or 443), 65535))
    _cancel = False


def request_monitor_cancel() -> None:
    global _cancel
    _cancel = True


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _f5_process_running_native():
    """Import seam for tests / native process snapshot."""
    from app.vpn_tunnel_detect import _f5_process_running_native as _native

    return _native()


def _f5_process_running() -> bool | None:
    """Return True if an F5 Edge Client process is running, False if not, None on query failure."""
    try:
        native = _f5_process_running_native()
        if native is not None:
            return native
    except Exception:  # noqa: BLE001
        pass
    try:
        r = run_silent(["tasklist", "/FO", "CSV", "/NH"], timeout=3)
        if r.returncode != 0:
            return None
        text_low = _decode(r.stdout).lower()
        return any(proc in text_low for proc in _F5_PROCESS_NAMES)
    except Exception:  # noqa: BLE001
        return None


def _probe_vpn_adapter_runtime(*, force: bool = False) -> tuple[bool | None, bool | None, str]:
    """Return (adapter_installed, tunnel_connected, assigned_ip).

    ``adapter_connected`` semantics = F5 RAS/PPP tunnel up — NOT F5 NDIS adapter link.
    No cross-sample cache: each call performs a fresh native probe.
    """
    del force  # retained for call-site compatibility; never reuse stale tunnel state
    probe = probe_f5_tunnel()
    return probe.adapter_installed, probe.tunnel_connected, probe.adapter_ip


def _last_probe_detail() -> TunnelProbeResult:
    """Run a fresh detailed probe (diagnosis / logging)."""
    return probe_f5_tunnel()


def _tcp_ms(host: str, port: int = 443, timeout: float = 5.0) -> float | None:
    if not host:
        return None
    try:
        t0 = time.perf_counter()
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - t0) * 1000
    except Exception:  # noqa: BLE001
        return None


def _resolve_internal_target() -> tuple[str, int]:
    if _pending_internal_host:
        return _pending_internal_host, _pending_internal_port
    try:
        cfg = load_config()
        raw = str(getattr(cfg, "internal_target", "") or "").strip()
        if raw:
            raw = re.sub(r"^https?://", "", raw, flags=re.I).split("/", 1)[0]
            if ":" in raw and raw.count(":") == 1:
                h, p = raw.split(":", 1)
                return h.strip(), int(p)
            return raw, 443
    except Exception:  # noqa: BLE001
        pass
    return "", 443


def probe_vpn_tunnel_state() -> tuple[str, list[str]]:
    """One-shot tunnel classification for diagnosis.

    Returns (state, evidence) where state is connected | disconnected | unknown.
    Process presence or F5 NDIS adapter link alone never yields 'connected'.
    """
    probe = _last_probe_detail()
    evidence = list(probe.evidence)
    evidence.extend(
        [
            f"어댑터 설치: {probe.adapter_installed}",
            f"터널 연결: {probe.tunnel_connected}",
            f"VPN IP: {probe.adapter_ip or '(없음)'}",
            f"RAS entry: {probe.ras_entry_name or '(없음)'}",
            f"RAS device: {probe.ras_device_name or '(없음)'}",
            f"F5 근거: {probe.f5_reason or '(없음)'}",
            f"조회방식: {probe.method}",
            f"소요ms: {probe.elapsed_ms:.1f}",
            f"판정: {probe.state}",
        ]
    )
    return probe.state, evidence


def _classify_tunnel_state(
    adapter_installed: bool | None,
    adapter_connected: bool | None,
    adapter_ip: str,
    process_ok: bool | None,
    internal_ok: bool | None,
) -> str:
    """Legacy helper for tests/monitor samples.

    ``adapter_connected`` means F5 tunnel up (RAS/PPP), not NDIS adapter link.
    Internal TCP success alone must not force connected.
    """
    del internal_ok  # never promote server/internal TCP to tunnel-connected
    if adapter_connected is True and bool(adapter_ip):
        return "connected"
    if adapter_connected is True and not adapter_ip:
        return "unknown"
    if adapter_connected is False:
        return "disconnected"
    if adapter_installed is None and adapter_connected is None:
        return "unknown"
    if process_ok is True and adapter_connected is None:
        return "unknown"
    if adapter_connected is None:
        return "unknown"
    return "unknown"


def run_monitor(
    log: LogFn | None = None,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> MonitorResult:
    def _log(m: str) -> None:
        if log:
            log(m)

    def _is_cancelled() -> bool:
        return bool(_cancel or (cancel_check and cancel_check()))

    global _cancel
    _cancel = False
    seconds = _pending_seconds
    interval = _pending_interval
    fqdn, _src = resolve_vpn_fqdn()
    host = fqdn or ""
    internal_host, internal_port = _resolve_internal_target()

    _log(f"VPN 연결 모니터링 시작 ({seconds}초, 간격 {interval}초)")
    if host:
        _log(f"  VPN 서버 TCP 대상: {host}:443 (서버 TCP 성공만으로 터널 연결을 확정하지 않음)")
    else:
        _log("  VPN 도메인이 없어 서버 TCP 측정은 건너뜁니다.")
    if internal_host:
        _log(f"  내부 목적지 대상: {internal_host}:{internal_port}")

    result = MonitorResult()
    prev_state: str | None = None
    deadline = time.monotonic() + seconds
    _log("연결 감지는 Windows RAS Native API를 사용합니다 (F5 NDIS 어댑터 링크≠터널).")

    while time.monotonic() < deadline:
        if _is_cancelled():
            result.cancelled = True
            _log("사용자 요청으로 모니터링이 중지되었습니다.")
            break

        # Fresh probe every sample — never reuse prior tunnel cache.
        sample_t0 = time.perf_counter()
        probe = probe_f5_tunnel(user_host=host)
        probe_ms = (time.perf_counter() - sample_t0) * 1000
        adapter_installed = probe.adapter_installed
        adapter_connected = probe.tunnel_connected
        adapter_ip = probe.adapter_ip
        proc_ok = _f5_process_running()
        tcp = _tcp_ms(host, timeout=2.0) if host else None

        internal_ok: bool | None = None
        internal_detail = ""
        if internal_host:
            int_ms = _tcp_ms(internal_host, internal_port, timeout=2.0)
            if int_ms is not None:
                internal_ok = True
                internal_detail = f"OK ({int_ms:.0f}ms)"
            else:
                internal_ok = False
                internal_detail = "실패"

        if probe.state == "unknown" or adapter_installed is None or proc_ok is None:
            result.check_errors += 1

        tunnel_state = probe.state
        # unknown must never count as disconnect/reconnect vs previous connected

        note = ""
        if prev_state is None:
            if tunnel_state == "connected":
                result.initial_state = "started_connected"
                note = "모니터링 시작 시 연결 확인됨"
            elif tunnel_state == "disconnected":
                result.initial_state = "started_disconnected"
                note = "모니터링 시작 시 미연결 상태"
                _log(f"[INFO] {note}")
            else:
                result.initial_state = "started_unknown"
                note = "모니터링 시작 시 터널 상태 확인 불가"
                _log(f"[WARN] {note}")
        elif prev_state == "connected" and tunnel_state == "disconnected":
            result.disconnects += 1
            note = "연결 중단 감지"
            _log(f"[ERROR] {note}")
        elif prev_state == "disconnected" and tunnel_state == "connected":
            result.reconnects += 1
            note = "재연결 감지"
            _log(f"[INFO] {note}")
        elif tunnel_state == "unknown":
            note = "터널 상태 확인 불가"
            # Keep prev_state unchanged for disconnect accounting when unknown
            # (do not treat unknown as edge). Still record sample state as unknown.

        ts = time.strftime("%H:%M:%S")
        tcp_s = f"{tcp:.0f}ms" if tcp is not None else ("미측정" if not host else "실패")
        proc_s = "OK" if proc_ok is True else ("NO" if proc_ok is False else "ERR")
        adp_s = (
            "UP"
            if adapter_connected is True
            else ("DOWN" if adapter_connected is False else "UNKNOWN")
        )
        ip_s = adapter_ip or "-"
        int_s = f" internal={internal_detail}" if internal_host else ""
        _log(
            f"[{ts}] tunnel={tunnel_state.upper()} adapter={adp_s}(ip={ip_s}) "
            f"proc={proc_s} server={tcp_s}{int_s} probe={probe_ms:.0f}ms "
            f"method={probe.method} reason={probe.f5_reason or '-'}"
        )

        result.samples.append(
            MonitorSample(
                ts=time.strftime("%Y-%m-%d %H:%M:%S"),
                adapter_installed=adapter_installed,
                adapter_connected=adapter_connected,
                adapter_ip=adapter_ip,
                process_ok=proc_ok,
                server_tcp_ms=tcp,
                internal_dest_ok=internal_ok,
                internal_dest_detail=internal_detail,
                tunnel_state=tunnel_state,
                note=note,
            )
        )
        if tunnel_state != "unknown":
            prev_state = tunnel_state
        elif prev_state is None:
            prev_state = "unknown"

        end = time.monotonic() + interval
        while time.monotonic() < end:
            if _is_cancelled() or time.monotonic() >= deadline:
                if _is_cancelled():
                    result.cancelled = True
                break
            time.sleep(0.5)
        if result.cancelled:
            _log("사용자 요청으로 모니터링이 중지되었습니다.")
            break

    out = troubleshoot_dir() / "02_Network"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"vpn_monitor_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    lines = [
        "===== VPN 연결 모니터링 =====",
        f"duration_sec={seconds} interval={interval} server={host or '(none)'} "
        f"internal={f'{internal_host}:{internal_port}' if internal_host else '(none)'}",
        f"initial_state={result.initial_state} disconnects={result.disconnects} "
        f"reconnects={result.reconnects} check_errors={result.check_errors} "
        f"cancelled={result.cancelled} samples={len(result.samples)}",
        "※ 어댑터 등록 또는 서버 TCP 성공만으로는 VPN 터널 연결로 판정하지 않습니다.",
        "",
    ]
    for s in result.samples:
        tcp = f"{s.server_tcp_ms:.0f}ms" if s.server_tcp_ms is not None else "-"
        lines.append(
            f"{s.ts}\ttunnel={s.tunnel_state}\tadapter_installed={s.adapter_installed}\t"
            f"adapter_connected={s.adapter_connected}\tip={s.adapter_ip or '-'}\t"
            f"proc={s.process_ok}\tserver_tcp={tcp}\tinternal={s.internal_dest_detail or '-'}\t{s.note}"
        )
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    result.path = str(path)
    _log(f"저장: {path}")
    _log(
        f"요약 — 초기={result.initial_state}, 중단={result.disconnects}회, "
        f"재연결={result.reconnects}회, 검사오류={result.check_errors}회, 취소={result.cancelled}"
    )
    return result
