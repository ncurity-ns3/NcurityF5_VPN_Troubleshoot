"""Timed VPN connection monitoring with separated process, adapter, tunnel, server, and internal probes."""

from __future__ import annotations

import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.config import load_config
from app.health import VPN_ADAPTER_NAME, _vpn_adapter_ok
from app.paths import troubleshoot_dir
from app.resolve import resolve_vpn_fqdn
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


def _f5_process_running() -> bool | None:
    """Return True if an F5 Edge Client process is running, False if not, None on query failure."""
    try:
        r = run_silent(["tasklist", "/FO", "CSV", "/NH"], timeout=10)
        if r.returncode != 0:
            return None
        text_low = _decode(r.stdout).lower()
        return any(proc in text_low for proc in _F5_PROCESS_NAMES)
    except Exception:  # noqa: BLE001
        return None


_F5_IFACE_MARKERS = (
    "f5 networks vpn adapter",
    "f5 networks",
    "f5 vpn",
    "big-ip edge",
    "f5epg",
)
_THIRD_PARTY_VPN_MARKERS = (
    "cisco anyconnect",
    "globalprotect",
    "wireguard",
    "nordlynx",
    "tailscale",
    "openvpn",
    "forticlient",
    "checkpoint",
    "pulse secure",
    "sonicwall",
    "ztna",
)


def _as_list(payload: object) -> list[dict]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        return [payload]
    return []


def _ps_json(script: str, timeout: int = 25) -> object | None:
    """Run PowerShell and parse JSON (supports Korean/English Windows)."""
    import json

    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        script,
    ]
    try:
        r = run_silent(cmd, timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
    if r.returncode != 0:
        return None
    text = _decode(r.stdout).strip()
    if not text:
        return []
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return None


def _is_f5_iface(name: str, desc: str) -> bool:
    blob = f"{name} {desc}".lower()
    return any(m in blob for m in _F5_IFACE_MARKERS)


def _is_third_party_vpn(name: str, desc: str) -> bool:
    blob = f"{name} {desc}".lower()
    if _is_f5_iface(name, desc):
        return False
    return any(m in blob for m in _THIRD_PARTY_VPN_MARKERS) or (
        "vpn" in blob and "f5" not in blob
    )


def _status_up(status: str) -> bool | None:
    s = (status or "").strip().lower()
    if not s:
        return None
    if s in ("up", "connected", "연결됨"):
        return True
    if s in ("disconnected", "disabled", "not present", "down", "연결 끊김", "사용 안 함"):
        return False
    return None


def _probe_via_netadapter() -> tuple[bool | None, bool | None, str, list[str]] | None:
    """Structured probe via Get-NetAdapter / Get-NetIPAddress / RAS.

    Returns None if PowerShell probes are unavailable.
    """
    # Single PowerShell process — much faster than three separate launches
    bundled = _ps_json(
        "$ErrorActionPreference='SilentlyContinue'; "
        "$a=@(Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,ifIndex,MacAddress,InterfaceType); "
        "$i=@(Get-NetIPAddress -AddressFamily IPv4,IPv6 | Select-Object InterfaceAlias,InterfaceIndex,IPAddress,PrefixOrigin,AddressState); "
        "$v=@(); if (Get-Command Get-VpnConnection) { "
        "$v=@(Get-VpnConnection | Select-Object Name,ConnectionStatus,ServerAddress) }; "
        "[pscustomobject]@{adapters=$a; ips=$i; vpn=$v} | ConvertTo-Json -Compress -Depth 5",
        timeout=20,
    )
    if bundled is None or not isinstance(bundled, dict):
        return None
    adapters = _as_list(bundled.get("adapters"))
    ips = _as_list(bundled.get("ips"))
    ras = _as_list(bundled.get("vpn"))
    evidence: list[str] = []
    f5_rows = []
    for row in adapters:
        name = str(row.get("Name") or "")
        desc = str(row.get("InterfaceDescription") or "")
        if _is_f5_iface(name, desc):
            f5_rows.append(row)
            evidence.append(
                f"F5 IFACE name={name} desc={desc} status={row.get('Status')} ifIndex={row.get('ifIndex')}"
            )
        elif _is_third_party_vpn(name, desc):
            evidence.append(
                f"OTHER_VPN name={name} desc={desc} status={row.get('Status')} (F5 판정에서 제외)"
            )

    for row in ras:
        evidence.append(
            f"VPN_CONN name={row.get('Name')} status={row.get('ConnectionStatus')} "
            f"server={row.get('ServerAddress')}"
        )

    if not f5_rows:
        # Registry may still say installed; structured probe found no F5 iface
        return False, False, "", evidence

    adapter_installed = True
    adapter_connected: bool | None = None
    adapter_ip = ""
    up_flags = [_status_up(str(r.get("Status") or "")) for r in f5_rows]
    if any(f is True for f in up_flags):
        adapter_connected = True
    elif up_flags and all(f is False for f in up_flags):
        adapter_connected = False
    else:
        adapter_connected = None

    f5_indexes = {int(r["ifIndex"]) for r in f5_rows if r.get("ifIndex") is not None}
    f5_names = {str(r.get("Name") or "").lower() for r in f5_rows}
    for iprow in ips:
        try:
            idx = iprow.get("InterfaceIndex")
            alias = str(iprow.get("InterfaceAlias") or "").lower()
            addr = str(iprow.get("IPAddress") or "").strip()
            state = str(iprow.get("AddressState") or "").lower()
        except Exception:  # noqa: BLE001
            continue
        if not addr:
            continue
        if idx not in f5_indexes and alias not in f5_names:
            continue
        if state and state not in ("preferred", "deprecated", ""):
            continue
        if ":" in addr:
            # IPv6 — accept non-link-local
            if addr.lower().startswith("fe80:"):
                continue
            if not adapter_ip:
                adapter_ip = addr
                evidence.append(f"F5 IPv6={addr} ifIndex={idx}")
            continue
        if addr.startswith("169.254."):
            continue
        adapter_ip = addr
        adapter_connected = True
        evidence.append(f"F5 IPv4={addr} ifIndex={idx}")
        break

    return adapter_installed, adapter_connected, adapter_ip, evidence


def _probe_via_netsh_ipconfig(
    adapter_installed: bool | None,
) -> tuple[bool | None, bool | None, str]:
    """Legacy fallback using netsh + ipconfig text parsing."""
    adapter_connected: bool | None = None
    adapter_ip = ""
    try:
        r = run_silent(["netsh", "interface", "show", "interface"], timeout=10)
        if r.returncode == 0:
            text = _decode(r.stdout)
            matched_line = ""
            for line in text.splitlines():
                low = line.lower()
                if any(m in low for m in _F5_IFACE_MARKERS):
                    matched_line = line
                    break
            if matched_line:
                adapter_installed = True
                ml = matched_line.lower()
                if "연결 끊김" in matched_line or "disconnected" in ml:
                    adapter_connected = False
                elif "연결됨" in matched_line or "connected" in ml:
                    adapter_connected = True
            elif adapter_installed is False:
                adapter_connected = False
    except Exception:  # noqa: BLE001
        pass

    try:
        r_ip = run_silent(["ipconfig", "/all"], timeout=15)
        if r_ip.returncode == 0:
            ip_text = _decode(r_ip.stdout)
            in_f5_section = False
            media_disconnected = False
            for line in ip_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                if s.endswith(":") and (not line[:1].isspace()):
                    low = s.lower()
                    in_f5_section = any(m in low for m in _F5_IFACE_MARKERS)
                    media_disconnected = False
                    continue
                if not in_f5_section:
                    continue
                adapter_installed = True
                if "미디어 연결 끊김" in s or "media disconnected" in s.lower():
                    media_disconnected = True
                    adapter_connected = False
                m = re.search(r"IPv4[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", s, re.I)
                if m and not media_disconnected:
                    cand = m.group(1)
                    if not cand.startswith("169.254."):
                        adapter_ip = cand
                        adapter_connected = True
                m6 = re.search(r"IPv6[^:]*:\s*([0-9a-f:]+)", s, re.I)
                if m6 and not media_disconnected and not adapter_ip:
                    cand6 = m6.group(1)
                    if not cand6.lower().startswith("fe80:"):
                        adapter_ip = cand6
                        adapter_connected = True
    except Exception:  # noqa: BLE001
        pass
    return adapter_installed, adapter_connected, adapter_ip


_PROBE_CACHE: tuple[float, tuple[bool | None, bool | None, str]] | None = None
_PROBE_CACHE_TTL = 6.0


def _probe_vpn_adapter_runtime(*, force: bool = False) -> tuple[bool | None, bool | None, str]:
    """Return (adapter_installed, adapter_connected, assigned_ip).

    Uses fast netsh/ipconfig first, then structured Get-Net* when link state is inconclusive.
    Process presence alone never marks connected. Third-party VPN ifaces are ignored
    for F5 tunnel classification. Brief cache avoids repeated PowerShell cost in monitors.
    """
    global _PROBE_CACHE
    now = time.monotonic()
    if not force and _PROBE_CACHE is not None:
        ts, cached = _PROBE_CACHE
        if now - ts < _PROBE_CACHE_TTL:
            return cached

    installed, reg_status = _vpn_adapter_ok()
    if reg_status.startswith("확인 실패"):
        adapter_installed: bool | None = None
    else:
        adapter_installed = installed

    fast_installed, fast_connected, fast_ip = _probe_via_netsh_ipconfig(adapter_installed)
    if fast_connected is True and fast_ip:
        result = (fast_installed, True, fast_ip)
        _PROBE_CACHE = (now, result)
        return result
    if fast_connected is False and fast_installed is False:
        result = (False, False, "")
        _PROBE_CACHE = (now, result)
        return result

    structured = _probe_via_netadapter()
    if structured is not None:
        ps_installed, ps_connected, ps_ip, _ev = structured
        if ps_installed is True:
            adapter_installed = True
        elif ps_installed is False and adapter_installed is not True:
            adapter_installed = False
        if ps_installed is False and installed is True:
            result = (True, False, "")
            _PROBE_CACHE = (now, result)
            return result
        if ps_connected is not None or ps_ip:
            result = (adapter_installed, ps_connected, ps_ip or fast_ip)
            _PROBE_CACHE = (now, result)
            return result
        if fast_connected is not None:
            result = (
                adapter_installed if adapter_installed is not None else fast_installed,
                fast_connected,
                fast_ip,
            )
            _PROBE_CACHE = (now, result)
            return result
        result = (adapter_installed, ps_connected, ps_ip)
        _PROBE_CACHE = (now, result)
        return result

    result = (fast_installed, fast_connected, fast_ip)
    _PROBE_CACHE = (now, result)
    return result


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
    Process presence alone never yields 'connected'.
    """
    installed, connected, adapter_ip = _probe_vpn_adapter_runtime()
    process_ok = _f5_process_running()
    state = _classify_tunnel_state(installed, connected, adapter_ip, process_ok, None)
    evidence = [
        f"어댑터 설치: {installed}",
        f"어댑터 연결: {connected}",
        f"VPN IP: {adapter_ip or '(없음)'}",
        f"F5 프로세스: {process_ok}",
        f"판정: {state}",
    ]
    return state, evidence


def _classify_tunnel_state(
    adapter_installed: bool | None,
    adapter_connected: bool | None,
    adapter_ip: str,
    process_ok: bool | None,
    internal_ok: bool | None,
) -> str:
    """Classify verifiable VPN tunnel state without equating adapter registration or server TCP to connected.

    - 'connected'    : adapter is actively connected AND (valid tunnel IP assigned OR internal dest reachable)
    - 'disconnected' : adapter not installed / disconnected, or connected without IP while F5 process not running
    - 'unknown'      : probe commands failed or link state cannot confirm an active tunnel
    """
    if adapter_installed is None and adapter_connected is None:
        return "unknown"
    if adapter_installed is False or adapter_connected is False:
        return "disconnected"
    if adapter_connected is True and (bool(adapter_ip) or internal_ok is True):
        if process_ok is False and not adapter_ip:
            return "disconnected"
        return "connected"
    if adapter_connected is None:
        return "unknown"
    # adapter_connected is True, no IP & no internal probe confirmation -> cannot confirm tunnel
    if process_ok is False:
        return "disconnected"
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

    while time.monotonic() < deadline:
        if _is_cancelled():
            result.cancelled = True
            _log("사용자 요청으로 모니터링이 중지되었습니다.")
            break

        adapter_installed, adapter_connected, adapter_ip = _probe_vpn_adapter_runtime()
        proc_ok = _f5_process_running()
        tcp = _tcp_ms(host) if host else None

        internal_ok: bool | None = None
        internal_detail = ""
        if internal_host:
            int_ms = _tcp_ms(internal_host, internal_port, timeout=4.0)
            if int_ms is not None:
                internal_ok = True
                internal_detail = f"OK ({int_ms:.0f}ms)"
            else:
                internal_ok = False
                internal_detail = "실패"

        if adapter_installed is None or proc_ok is None:
            result.check_errors += 1

        tunnel_state = _classify_tunnel_state(
            adapter_installed,
            adapter_connected,
            adapter_ip,
            proc_ok,
            internal_ok,
        )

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
            f"proc={proc_s} server={tcp_s}{int_s}"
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
        prev_state = tunnel_state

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
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    result.path = str(path)
    _log(f"저장: {path}")
    _log(
        f"요약 — 초기={result.initial_state}, 중단={result.disconnects}회, "
        f"재연결={result.reconnects}회, 검사오류={result.check_errors}회, 취소={result.cancelled}"
    )
    return result
