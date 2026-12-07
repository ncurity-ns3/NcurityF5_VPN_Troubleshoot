"""VPN before/after network snapshots and comparison (no PowerShell flash)."""

from __future__ import annotations

import json
import re
import socket
import time
import winreg
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]


@dataclass
class NetSnapshot:
    label: str
    captured_at: str
    adapters: list[str] = field(default_factory=list)
    ipv4_addrs: list[str] = field(default_factory=list)
    default_gateways: list[str] = field(default_factory=list)
    dns_servers: list[str] = field(default_factory=list)
    vpn_adapter_present: bool = False
    winhttp_proxy: str = ""
    user_proxy_enable: str = ""
    user_proxy_server: str = ""
    public_dns_ok: str = ""
    public_https_ok: str = ""
    raw_ipconfig: str = ""
    raw_route: str = ""


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _winhttp_proxy() -> str:
    try:
        r = run_silent(["netsh", "winhttp", "show", "proxy"], timeout=15)
        return _decode(r.stdout).strip() or "(없음)"
    except Exception as exc:  # noqa: BLE001
        return f"(오류: {exc})"


def _user_proxy() -> tuple[str, str]:
    path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            enable = ""
            server = ""
            try:
                enable = str(winreg.QueryValueEx(key, "ProxyEnable")[0])
            except OSError:
                pass
            try:
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except OSError:
                pass
            return enable, server
    except OSError:
        return "", ""


def _parse_ipconfig(text: str) -> tuple[list[str], list[str], list[str], list[str], bool]:
    adapters: list[str] = []
    ipv4: list[str] = []
    gws: list[str] = []
    dns: list[str] = []
    vpn = False
    current = ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.endswith(":") and (
            "어댑터" in s or "adapter" in s.lower() or "이더넷" in s or "Ethernet" in s
        ):
            current = s.rstrip(":")
            adapters.append(current)
            if "f5" in current.lower() or "vpn" in current.lower():
                vpn = True
            continue
        m = re.search(r"IPv4[^:]*:\s*([0-9.]+)", s, re.I)
        if m:
            ipv4.append(m.group(1))
        m = re.search(r"(기본 게이트웨이|Default Gateway)[^:]*:\s*(\S+)", s, re.I)
        if m and m.group(2) not in (".", ""):
            gws.append(m.group(2))
        m = re.search(r"(DNS[^:]*서버|DNS Servers)[^:]*:\s*(\S+)", s, re.I)
        if m and re.match(r"[0-9.]+", m.group(2)):
            dns.append(m.group(2))
        elif dns and re.match(r"^[0-9.]+$", s):
            dns.append(s)
    return adapters, ipv4, gws, dns, vpn


def _probe_dns(host: str = "www.google.com") -> str:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addrs = sorted({i[4][0] for i in infos})
        return f"OK ({', '.join(addrs[:3])})"
    except Exception as exc:  # noqa: BLE001
        return f"실패 ({exc})"


def _probe_https(url: str = "https://www.google.com", timeout: int = 8) -> str:
    try:
        req = Request(url, method="GET", headers={"User-Agent": "F5-VPN-Troubleshoot/1.5"})
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return f"OK (HTTP {resp.status})"
    except Exception as exc:  # noqa: BLE001
        return f"실패 ({exc})"


def capture_snapshot(label: str, log: LogFn | None = None) -> NetSnapshot:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log(f"네트워크 스냅샷 수집: {label}")
    ip = run_silent(["ipconfig", "/all"], timeout=60)
    route = run_silent(["route", "print"], timeout=60)
    text_ip = _decode(ip.stdout)
    text_rt = _decode(route.stdout)
    adapters, ipv4, gws, dns, vpn = _parse_ipconfig(text_ip)
    enable, server = _user_proxy()
    snap = NetSnapshot(
        label=label,
        captured_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        adapters=adapters,
        ipv4_addrs=ipv4,
        default_gateways=gws,
        dns_servers=dns,
        vpn_adapter_present=vpn or ("F5 Networks VPN Adapter" in text_ip),
        winhttp_proxy=_winhttp_proxy(),
        user_proxy_enable=enable,
        user_proxy_server=server,
        public_dns_ok=_probe_dns(),
        public_https_ok=_probe_https(),
        raw_ipconfig=text_ip,
        raw_route=text_rt,
    )
    _log(f"  IPv4: {', '.join(ipv4[:6]) or '(없음)'}")
    _log(f"  Gateway: {', '.join(gws[:4]) or '(없음)'}")
    _log(f"  DNS: {', '.join(dns[:4]) or '(없음)'}")
    _log(f"  공인 DNS: {snap.public_dns_ok} / HTTPS: {snap.public_https_ok}")
    return snap


def snapshot_path(label: str) -> Path:
    base = troubleshoot_dir() / "05_Comparison"
    base.mkdir(parents=True, exist_ok=True)
    safe = "before" if "before" in label.lower() or "전" in label else "after"
    if "before" in label.lower() or label.endswith("전") or "연결 전" in label:
        safe = "before"
    elif "after" in label.lower() or "연결 후" in label:
        safe = "after"
    else:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", label)[:40] or "snap"
    return base / f"snapshot_{safe}.json"


def save_snapshot(snap: NetSnapshot, path: Path | None = None) -> Path:
    out = path or snapshot_path(snap.label)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(snap)
    # Keep raw dumps in sibling txt to keep JSON smaller for compare
    raw_ip = out.with_name(out.stem + "_ipconfig.txt")
    raw_rt = out.with_name(out.stem + "_route.txt")
    raw_ip.write_text(snap.raw_ipconfig, encoding="utf-8-sig")
    raw_rt.write_text(snap.raw_route, encoding="utf-8-sig")
    payload["raw_ipconfig"] = str(raw_ip.name)
    payload["raw_route"] = str(raw_rt.name)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def load_snapshot(path: Path) -> NetSnapshot | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return NetSnapshot(
        label=data.get("label", ""),
        captured_at=data.get("captured_at", ""),
        adapters=list(data.get("adapters") or []),
        ipv4_addrs=list(data.get("ipv4_addrs") or []),
        default_gateways=list(data.get("default_gateways") or []),
        dns_servers=list(data.get("dns_servers") or []),
        vpn_adapter_present=bool(data.get("vpn_adapter_present")),
        winhttp_proxy=str(data.get("winhttp_proxy") or ""),
        user_proxy_enable=str(data.get("user_proxy_enable") or ""),
        user_proxy_server=str(data.get("user_proxy_server") or ""),
        public_dns_ok=str(data.get("public_dns_ok") or ""),
        public_https_ok=str(data.get("public_https_ok") or ""),
    )


def compare_snapshots(before: NetSnapshot, after: NetSnapshot) -> tuple[str, list[tuple[str, str, str]]]:
    rows: list[tuple[str, str, str]] = [
        ("수집 시각", before.captured_at, after.captured_at),
        ("VPN 어댑터", str(before.vpn_adapter_present), str(after.vpn_adapter_present)),
        ("IPv4", ", ".join(before.ipv4_addrs[:8]) or "-", ", ".join(after.ipv4_addrs[:8]) or "-"),
        (
            "Default Gateway",
            ", ".join(before.default_gateways[:4]) or "-",
            ", ".join(after.default_gateways[:4]) or "-",
        ),
        (
            "DNS Server",
            ", ".join(before.dns_servers[:4]) or "-",
            ", ".join(after.dns_servers[:4]) or "-",
        ),
        ("User ProxyEnable", before.user_proxy_enable or "-", after.user_proxy_enable or "-"),
        ("User ProxyServer", before.user_proxy_server or "-", after.user_proxy_server or "-"),
        ("공인 DNS", before.public_dns_ok, after.public_dns_ok),
        ("공인 HTTPS", before.public_https_ok, after.public_https_ok),
    ]
    notes: list[str] = []
    if before.public_https_ok.startswith("OK") and not after.public_https_ok.startswith("OK"):
        notes.append("VPN 연결 후 외부 HTTPS 접속이 실패했습니다. DNS·라우팅·프록시 정책을 확인하세요.")
    if set(before.dns_servers) != set(after.dns_servers):
        notes.append("DNS 서버가 변경되었습니다.")
    if set(before.default_gateways) != set(after.default_gateways):
        notes.append("기본 게이트웨이/경로가 변경되었습니다.")
    if not before.vpn_adapter_present and after.vpn_adapter_present:
        notes.append("VPN 가상 어댑터가 연결 후에 확인되었습니다.")
    if before.vpn_adapter_present and not after.vpn_adapter_present:
        notes.append("연결 후 VPN 어댑터가 보이지 않습니다.")
    if not notes:
        notes.append("주요 항목에서 뚜렷한 이상 패턴은 보이지 않습니다. 필요 시 목적지 통신 테스트를 진행하세요.")
    summary = "\n".join(f"· {n}" for n in notes)
    return summary, rows


def write_comparison_html(
    before: NetSnapshot,
    after: NetSnapshot,
    summary: str,
    rows: list[tuple[str, str, str]],
) -> Path:
    out_dir = troubleshoot_dir() / "05_Comparison"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "comparison.html"
    tr = "".join(
        f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>"
        for a, b, c in rows
    )
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>VPN 연결 전후 비교</title>
<style>
body{{font-family:Segoe UI,sans-serif;margin:24px;color:#111}}
table{{border-collapse:collapse;width:100%;margin-top:16px}}
th,td{{border:1px solid #ddd;padding:8px;text-align:left;vertical-align:top}}
th{{background:#f5f7fa}}
.note{{background:#fff8e6;padding:12px;border-left:4px solid #f0a500;margin-top:16px}}
</style></head><body>
<h1>VPN 연결 전·후 환경 비교</h1>
<p>연결 전: {before.captured_at} / 연결 후: {after.captured_at}</p>
<div class="note"><pre>{summary}</pre></div>
<table><thead><tr><th>항목</th><th>연결 전</th><th>연결 후</th></tr></thead>
<tbody>{tr}</tbody></table>
<p style="color:#666;margin-top:24px">ICMP 미사용. 실패만으로 장애를 확정하지 마세요.</p>
</body></html>"""
    path.write_text(html, encoding="utf-8")
    return path
