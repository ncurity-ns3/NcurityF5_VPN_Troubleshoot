"""Before / After VPN network snapshot & structured comparison (adapters, routes, split-tunneling, PAC/proxy)."""

from __future__ import annotations

import html
import json
import re
import time
import uuid
import winreg
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]

_SESSION_ID = ""
_MAX_SESSION_GAP_SEC = 12 * 3600


def current_snapshot_session_id() -> str:
    global _SESSION_ID
    if not _SESSION_ID:
        _SESSION_ID = f"sess-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return _SESSION_ID


def reset_snapshot_session_id() -> str:
    global _SESSION_ID
    _SESSION_ID = f"sess-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return _SESSION_ID


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


@dataclass
class AdapterSnapshot:
    name: str
    # vpn | physical | virtual
    kind: str
    connected: bool
    ipv4_addrs: list[str] = field(default_factory=list)
    gateways: list[str] = field(default_factory=list)
    dns_servers: list[str] = field(default_factory=list)


@dataclass
class RouteEntry:
    network: str
    netmask: str
    gateway: str
    interface: str
    metric: str = ""

    def key(self) -> str:
        return f"{self.network}/{self.netmask}"

    def summary(self) -> str:
        return f"{self.network}/{self.netmask} -> {self.gateway} (if {self.interface}, m={self.metric})"


@dataclass
class NetworkSnapshot:
    label: str
    captured_at: str
    session_id: str = ""
    captured_epoch: float = 0.0
    adapters: list[str] = field(default_factory=list)
    adapter_details: list[dict] = field(default_factory=list)
    ipv4_addrs: list[str] = field(default_factory=list)
    default_gateways: list[str] = field(default_factory=list)
    dns_servers: list[str] = field(default_factory=list)
    routes: list[dict] = field(default_factory=list)
    winhttp_proxy: str = ""
    user_proxy: str = ""
    pac_url: str = ""
    public_test_ok: bool | None = None
    public_test_detail: str = ""
    ipconfig_ok: bool = True
    route_ok: bool = True
    parse_errors: list[str] = field(default_factory=list)
    command_errors: list[str] = field(default_factory=list)
    raw_ipconfig: str = ""
    raw_route: str = ""


def _classify_adapter_kind(header_name: str, description: str) -> str:
    joined = f"{header_name} {description}".lower()
    if any(
        k in joined
        for k in (
            "f5 networks",
            "f5 vpn",
            "tap-windows",
            "wireguard",
            "cisco anyconnect",
            "fortinet",
            "globalprotect",
            "ppp adapter",
            "ppp 어댑터",
            "wan miniport (pppoe)",
            "wan miniport (pptp)",
            "wan miniport (l2tp)",
        )
    ) or ("vpn" in joined and "hyper-v" not in joined):
        return "vpn"
    if any(k in joined for k in ("vmware", "virtualbox", "hyper-v", "wsl", "vethernet", "loopback", "teredo", "isatap")):
        return "virtual"
    return "physical"


def parse_ipconfig_all(text: str) -> tuple[list[AdapterSnapshot], list[str]]:
    """Parse Windows ipconfig /all (Korean & English) into structured per-adapter snapshots."""
    adapters: list[AdapterSnapshot] = []
    parse_errors: list[str] = []
    if not text.strip():
        return [], ["ipconfig /all 출력이 비어 있습니다."]

    cur_name = ""
    cur_desc = ""
    cur_connected = True
    cur_ips: list[str] = []
    cur_gws: list[str] = []
    cur_dns: list[str] = []
    in_dns_block = False

    def _flush() -> None:
        nonlocal cur_name, cur_desc, cur_connected, cur_ips, cur_gws, cur_dns
        if not cur_name:
            return
        adapters.append(
            AdapterSnapshot(
                name=cur_name,
                kind=_classify_adapter_kind(cur_name, cur_desc),
                connected=cur_connected and (bool(cur_ips) or bool(cur_gws)),
                ipv4_addrs=list(dict.fromkeys(cur_ips)),
                gateways=list(dict.fromkeys(cur_gws)),
                dns_servers=list(dict.fromkeys(cur_dns)),
            )
        )
        cur_name = ""
        cur_desc = ""
        cur_connected = True
        cur_ips = []
        cur_gws = []
        cur_dns = []

    ip_re = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)")

    for line in text.splitlines():
        if not line.strip():
            in_dns_block = False
            continue
        # Section header: non-indented line ending with ":"
        if not line[0].isspace() and line.strip().endswith(":"):
            low_hdr = line.lower()
            if "windows ip" in low_hdr:
                continue
            _flush()
            cur_name = line.strip().rstrip(":")
            in_dns_block = False
            continue

        if not cur_name:
            continue

        s = line.strip()
        if "미디어 상태" in s or "media state" in s.lower():
            in_dns_block = False
            if "연결 끊김" in s or "disconnected" in s.lower():
                cur_connected = False
            continue
        if "설명" in s or "description" in s.lower():
            in_dns_block = False
            if ":" in s:
                cur_desc = s.split(":", 1)[1].strip()
            continue
        if "ipv4" in s.lower():
            in_dns_block = False
            m = ip_re.search(s)
            if m:
                cur_ips.append(m.group(1))
            continue
        if "기본 게이트웨이" in s or "default gateway" in s.lower():
            in_dns_block = False
            for m in ip_re.findall(s):
                cur_gws.append(m)
            continue
        if "dns 서버" in s.lower() or "dns servers" in s.lower():
            in_dns_block = True
            for m in ip_re.findall(s):
                cur_dns.append(m)
            continue
        if in_dns_block:
            if ":" not in s:
                for m in ip_re.findall(s):
                    cur_dns.append(m)
            else:
                in_dns_block = False

    _flush()
    if not adapters:
        parse_errors.append("ipconfig /all에서 어댑터 항목을 파싱하지 못했습니다.")
    return adapters, parse_errors


def parse_ipv4_routes(text: str) -> tuple[list[RouteEntry], list[str]]:
    """Parse IPv4 routing table entries from `route print`."""
    entries: list[RouteEntry] = []
    errors: list[str] = []
    if not text.strip():
        return [], ["route print 출력이 비어 있습니다."]
    row_re = re.compile(
        r"^\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)\s+"
        r"([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)\s+"
        r"(\S+)\s+"
        r"([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)\s+"
        r"(\d+)\s*$"
    )
    for line in text.splitlines():
        m = row_re.match(line)
        if m:
            entries.append(
                RouteEntry(
                    network=m.group(1),
                    netmask=m.group(2),
                    gateway=m.group(3),
                    interface=m.group(4),
                    metric=m.group(5),
                )
            )
    if not entries:
        errors.append("route print에서 IPv4 라우팅 경로를 파싱하지 못했습니다.")
    return entries, errors


def _read_user_proxy_and_pac() -> tuple[str, str]:
    proxy_str = "미사용"
    pac_str = "없음"
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            try:
                en, _ = winreg.QueryValueEx(key, "ProxyEnable")
            except OSError:
                en = 0
            try:
                srv, _ = winreg.QueryValueEx(key, "ProxyServer")
            except OSError:
                srv = ""
            if int(en or 0):
                proxy_str = f"사용 ({srv or '주소 없음'})"
            try:
                pac, _ = winreg.QueryValueEx(key, "AutoConfigURL")
                if str(pac or "").strip():
                    pac_str = str(pac).strip()
            except OSError:
                pass
    except OSError:
        proxy_str = "조회 실패"
        pac_str = "조회 실패"
    return proxy_str, pac_str


# Backward-compatible helpers used by actions._collect_and_save_net_backup
def _parse_ipconfig(text: str) -> tuple[list[str], list[str], list[str], list[str], bool]:
    parsed, _errs = parse_ipconfig_all(text)
    adapters = [a.name for a in parsed]
    ipv4 = list(dict.fromkeys(ip for a in parsed for ip in a.ipv4_addrs))
    gws = list(dict.fromkeys(gw for a in parsed for gw in a.gateways))
    dns = list(dict.fromkeys(d for a in parsed for d in a.dns_servers))
    vpn = any(a.kind == "vpn" for a in parsed)
    return adapters, ipv4, gws, dns, vpn


def _user_proxy() -> tuple[bool, str]:
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            try:
                en, _ = winreg.QueryValueEx(key, "ProxyEnable")
            except OSError:
                en = 0
            try:
                srv, _ = winreg.QueryValueEx(key, "ProxyServer")
            except OSError:
                srv = ""
            return bool(int(en or 0)), str(srv or "")
    except OSError:
        return False, ""


def _winhttp_proxy() -> str:
    try:
        r = run_silent(["netsh", "winhttp", "show", "proxy"], timeout=15)
        if r.returncode != 0:
            return f"조회 실패 (exit={r.returncode})"
        return " ".join(_decode(r.stdout).split())[:240]
    except Exception as exc:  # noqa: BLE001
        return f"조회 예외 ({exc})"


def _probe_public_https(timeout: float = 6.0) -> tuple[bool, str]:
    try:
        req = Request("https://www.google.com/generate_204", method="HEAD")
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return True, f"HTTP {getattr(resp, 'status', 200)} (참고용 공인 테스트)"
    except Exception as exc:  # noqa: BLE001
        return False, f"미응답 ({exc.__class__.__name__} — 방화벽/프록시/정책 차단 가능, 인터넷 단절 확정 아님)"


def capture_snapshot(label: str, log: LogFn | None = None) -> NetworkSnapshot:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log(f"네트워크 스냅샷 수집 중 ({label})…")
    snap = NetworkSnapshot(
        label=label,
        captured_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        session_id=current_snapshot_session_id(),
        captured_epoch=time.time(),
    )

    # 1. ipconfig /all
    try:
        r = run_silent(["ipconfig", "/all"], timeout=20)
        snap.raw_ipconfig = _decode(r.stdout)
        if r.returncode != 0:
            snap.ipconfig_ok = False
            snap.command_errors.append(f"ipconfig /all 실패 (exit={r.returncode})")
            _log(f"  [경고] ipconfig /all 실패 (exit={r.returncode})")
        else:
            parsed_adapters, p_errs = parse_ipconfig_all(snap.raw_ipconfig)
            snap.parse_errors.extend(p_errs)
            snap.adapter_details = [asdict(a) for a in parsed_adapters]
            snap.adapters = [a.name for a in parsed_adapters]
            snap.ipv4_addrs = list(dict.fromkeys(ip for a in parsed_adapters for ip in a.ipv4_addrs))
            snap.default_gateways = list(dict.fromkeys(gw for a in parsed_adapters for gw in a.gateways))
            snap.dns_servers = list(dict.fromkeys(d for a in parsed_adapters for d in a.dns_servers))
    except Exception as exc:  # noqa: BLE001
        snap.ipconfig_ok = False
        snap.command_errors.append(f"ipconfig /all 예외: {exc}")

    # 2. route print
    try:
        r = run_silent(["route", "print"], timeout=20)
        snap.raw_route = _decode(r.stdout)
        if r.returncode != 0:
            snap.route_ok = False
            snap.command_errors.append(f"route print 실패 (exit={r.returncode})")
            _log(f"  [경고] route print 실패 (exit={r.returncode})")
        else:
            routes, r_errs = parse_ipv4_routes(snap.raw_route)
            snap.parse_errors.extend(r_errs)
            snap.routes = [asdict(rt) for rt in routes]
    except Exception as exc:  # noqa: BLE001
        snap.route_ok = False
        snap.command_errors.append(f"route print 예외: {exc}")

    # 3. WinHTTP proxy
    try:
        r = run_silent(["netsh", "winhttp", "show", "proxy"], timeout=15)
        if r.returncode != 0:
            snap.winhttp_proxy = f"조회 실패 (exit={r.returncode})"
            snap.command_errors.append(f"netsh winhttp show proxy 실패 (exit={r.returncode})")
        else:
            snap.winhttp_proxy = " ".join(_decode(r.stdout).split())[:240]
    except Exception as exc:  # noqa: BLE001
        snap.winhttp_proxy = f"조회 예외 ({exc})"

    # 4. User proxy + PAC
    snap.user_proxy, snap.pac_url = _read_user_proxy_and_pac()

    # 5. Public HTTPS probe (informational only)
    ok_pub, detail_pub = _probe_public_https()
    snap.public_test_ok = ok_pub
    snap.public_test_detail = detail_pub

    vpn_cnt = sum(1 for a in snap.adapter_details if a.get("kind") == "vpn" and a.get("connected"))
    phys_cnt = sum(1 for a in snap.adapter_details if a.get("kind") == "physical" and a.get("connected"))
    _log(
        f"  어댑터: 물리연결 {phys_cnt} / VPN연결 {vpn_cnt} · IP {len(snap.ipv4_addrs)}개 · "
        f"DNS {len(snap.dns_servers)}개 · 경로 {len(snap.routes)}개"
    )
    if snap.command_errors or snap.parse_errors:
        _log(f"  [주의] 수집/파싱 오류: {len(snap.command_errors)}건 / {len(snap.parse_errors)}건")
    return snap


def save_snapshot(snap: NetworkSnapshot) -> Path:
    base = troubleshoot_dir() / "05_Comparison"
    base.mkdir(parents=True, exist_ok=True)
    name = "snapshot_before.json" if "전" in snap.label else "snapshot_after.json"
    p = base / name
    from app.user_info import redact_json_value

    p.write_text(json.dumps(redact_json_value(asdict(snap)), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_snapshot(path: Path) -> NetworkSnapshot | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        known = set(NetworkSnapshot.__dataclass_fields__.keys())
        return NetworkSnapshot(**{k: v for k, v in raw.items() if k in known})
    except Exception:  # noqa: BLE001
        return None


def _fmt_adapters(snap: NetworkSnapshot, kind: str) -> str:
    items = [a for a in snap.adapter_details if a.get("kind") == kind]
    if not items:
        return "없음"
    parts = []
    for a in items:
        st = "연결됨" if a.get("connected") else "미연결"
        ips = ",".join(a.get("ipv4_addrs", [])) or "-"
        gws = ",".join(a.get("gateways", [])) or "-"
        dns = ",".join(a.get("dns_servers", [])) or "-"
        parts.append(f"{a.get('name')} [{st} | IP:{ips} | GW:{gws} | DNS:{dns}]")
    return " ; ".join(parts)


def diff_routes(
    before_routes: list[dict],
    after_routes: list[dict],
) -> tuple[list[str], list[str], list[str]]:
    """Return (added, removed, changed) route descriptions."""
    b_map = {
        f"{r.get('network')}/{r.get('netmask')}": f"{r.get('gateway')} (if {r.get('interface')})"
        for r in before_routes
    }
    a_map = {
        f"{r.get('network')}/{r.get('netmask')}": f"{r.get('gateway')} (if {r.get('interface')})"
        for r in after_routes
    }
    added = [f"{k} -> {a_map[k]}" for k in sorted(a_map.keys() - b_map.keys())]
    removed = [f"{k} -> {b_map[k]}" for k in sorted(b_map.keys() - a_map.keys())]
    changed = [
        f"{k}: {b_map[k]} -> {a_map[k]}"
        for k in sorted(b_map.keys() & a_map.keys())
        if b_map[k] != a_map[k]
    ]
    return added, removed, changed


def compare_snapshots(
    before: NetworkSnapshot,
    after: NetworkSnapshot,
) -> tuple[str, list[tuple[str, str, str]]]:
    """Compare before/after snapshots with session guard, route diff, and Split Tunneling awareness."""
    notes: list[str] = []

    # 1. Session & timestamp sanity check (prevent mixing stale snapshots)
    if before.session_id and after.session_id and before.session_id != after.session_id:
        notes.append(
            f"[주의] 연결 전({before.captured_at})과 연결 후({after.captured_at}) 스냅샷이 "
            "서로 다른 실행 세션에서 수집되었습니다. 동일 테스트 세션에서 다시 수집하는 것을 권장합니다."
        )
    if before.captured_epoch and after.captured_epoch:
        if after.captured_epoch < before.captured_epoch:
            notes.append("[주의] '연결 후' 스냅샷 시각이 '연결 전'보다 이전입니다. 이전 테스트 파일이 섞였을 수 있습니다.")
        elif (after.captured_epoch - before.captured_epoch) > _MAX_SESSION_GAP_SEC:
            notes.append("[주의] 두 스냅샷 간 시간 간격이 12시간을 초과했습니다.")

    # 2. Command / parse failures
    for lbl, snap in (("연결 전", before), ("연결 후", after)):
        if snap.command_errors:
            notes.append(f"[수집 오류 - {lbl}] " + "; ".join(snap.command_errors))
        if snap.parse_errors:
            notes.append(f"[파싱 오류 - {lbl}] " + "; ".join(snap.parse_errors))

    # 3. Route diff
    added_r, removed_r, changed_r = diff_routes(before.routes, after.routes)

    # 4. VPN vs Physical adapter & Split Tunneling assessment
    after_vpn_connected = [
        a for a in after.adapter_details if a.get("kind") == "vpn" and a.get("connected")
    ]
    before_phys_gws = {
        gw
        for a in before.adapter_details
        if a.get("kind") == "physical"
        for gw in a.get("gateways", [])
    }
    after_phys_gws = {
        gw
        for a in after.adapter_details
        if a.get("kind") == "physical"
        for gw in a.get("gateways", [])
    }

    if after_vpn_connected:
        if added_r and before_phys_gws and before_phys_gws == after_phys_gws:
            notes.append(
                f"VPN 어댑터 연결 및 사내 경로 {len(added_r)}건 추가 확인 — "
                "물리 기본 게이트웨이가 유지되는 정상적인 Split Tunneling 구성일 수 있습니다 (오류 아님)."
            )
        elif added_r or changed_r:
            notes.append(
                f"VPN 어댑터 연결 확인 (경로 추가 {len(added_r)}건 / 변경 {len(changed_r)}건 / 삭제 {len(removed_r)}건)."
            )
    else:
        notes.append("연결 후 스냅샷에서 활성 VPN 어댑터가 확인되지 않았습니다.")

    if set(before.dns_servers) != set(after.dns_servers):
        notes.append(
            "VPN 연결 전후 DNS 서버 구성이 변경되었습니다 "
            "(Split Tunneling 또는 사내 DNS 추가는 정상 동작일 수 있으며, 필요 시 목적지 통신 테스트로 확인하세요)."
        )

    if before.winhttp_proxy != after.winhttp_proxy or before.user_proxy != after.user_proxy or before.pac_url != after.pac_url:
        notes.append("프록시(WinHTTP / 사용자 프록시 / PAC) 설정 변화가 감지되었습니다.")

    if before.public_test_ok and after.public_test_ok is False:
        notes.append(
            "참고: 연결 후 공인 테스트 목적지(www.google.com) 응답이 확인되지 않았습니다. "
            "사내 보안 정책·프록시·Full Tunnel 차단일 수 있으므로 이 결과만으로 인터넷 장애를 확정하지 마세요."
        )

    rows: list[tuple[str, str, str]] = [
        ("수집 시각", before.captured_at, after.captured_at),
        ("세션 ID", before.session_id or "-", after.session_id or "-"),
        ("물리 어댑터", _fmt_adapters(before, "physical"), _fmt_adapters(after, "physical")),
        ("VPN 어댑터", _fmt_adapters(before, "vpn"), _fmt_adapters(after, "vpn")),
        ("IPv4 주소", ", ".join(before.ipv4_addrs) or "없음", ", ".join(after.ipv4_addrs) or "없음"),
        ("기본 게이트웨이", ", ".join(before.default_gateways) or "없음", ", ".join(after.default_gateways) or "없음"),
        ("DNS 서버", ", ".join(before.dns_servers) or "없음", ", ".join(after.dns_servers) or "없음"),
        ("라우팅 경로 수", f"{len(before.routes)}건", f"{len(after.routes)}건"),
        ("추가된 경로", "-", "; ".join(added_r[:15]) or "없음"),
        ("삭제된 경로", "-", "; ".join(removed_r[:15]) or "없음"),
        ("변경된 경로", "-", "; ".join(changed_r[:15]) or "없음"),
        ("WinHTTP 프록시", before.winhttp_proxy or "없음", after.winhttp_proxy or "없음"),
        ("사용자 프록시", before.user_proxy or "없음", after.user_proxy or "없음"),
        ("PAC (AutoConfigURL)", before.pac_url or "없음", after.pac_url or "없음"),
        ("공인 테스트 (참고)", before.public_test_detail or "-", after.public_test_detail or "-"),
    ]
    summary = "\n".join(notes) if notes else "연결 전후 유의미한 변화나 오류가 감지되지 않았습니다."
    return summary, rows


def write_comparison_html(
    before: NetworkSnapshot,
    after: NetworkSnapshot,
    summary: str,
    rows: list[tuple[str, str, str]],
) -> Path:
    base = troubleshoot_dir() / "05_Comparison"
    base.mkdir(parents=True, exist_ok=True)
    out = base / "comparison.html"
    tr = []
    for name, a, b in rows:
        changed = a != b
        cls = ' style="background:#FFFBEB;"' if changed else ""
        tr.append(
            f"<tr{cls}><td>{html.escape(name)}</td>"
            f"<td>{html.escape(a)}</td><td>{html.escape(b)}</td></tr>"
        )
    doc = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>VPN 연결 전후 비교</title>
<style>
body{{font-family:'Malgun Gothic',sans-serif;background:#F8FAFC;color:#111827;padding:24px;}}
h1{{font-size:20px;}} .box{{background:#fff;border:1px solid #E5E7EB;border-radius:10px;padding:16px;margin:12px 0;}}
table{{width:100%;border-collapse:collapse;background:#fff;}}
th,td{{border:1px solid #E5E7EB;padding:8px 10px;text-align:left;font-size:13px;vertical-align:top;}}
th{{background:#F3F4F6;}}
</style></head><body>
<h1>VPN 연결 전후 네트워크 비교</h1>
<div class="box"><b>요약 및 주의사항</b><pre style="white-space:pre-wrap;font-family:inherit;">{html.escape(summary)}</pre></div>
<table><tr><th>항목</th><th>VPN 연결 전 ({html.escape(before.captured_at)})</th><th>VPN 연결 후 ({html.escape(after.captured_at)})</th></tr>
{"".join(tr)}</table>
</body></html>"""
    from app.user_info import write_masked_text

    write_masked_text(out, doc, encoding="utf-8")
    return out
