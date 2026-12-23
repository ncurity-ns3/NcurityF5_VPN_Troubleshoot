"""Windows routing / tunnel-mode judgment from real OS query output.

Uses structured interface, address, and route data. Product code never looks for
fault-sim markers — mocks must emit the same Windows text the live PC produces.
"""

from __future__ import annotations

import csv
import io
import ipaddress
import re
from dataclasses import dataclass, field
from typing import Iterable

from app.net_snapshot import RouteEntry, parse_ipconfig_all, parse_ipv4_routes


def _parse_csv_rows(text: str) -> list[dict[str, str]]:
    """Parse PowerShell ConvertTo-Csv output with proper quoted-field handling."""
    raw = (text or "").strip()
    if not raw:
        return []
    # Drop UTF-8 BOM if present
    if raw.startswith("\ufeff"):
        raw = raw.lstrip("\ufeff")
    try:
        reader = csv.DictReader(io.StringIO(raw))
        rows: list[dict[str, str]] = []
        for row in reader:
            cleaned = {((k or "").strip()): ((v or "").strip() if v is not None else "") for k, v in row.items()}
            rows.append(cleaned)
        return rows
    except Exception:  # noqa: BLE001
        return []

_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


@dataclass
class InterfaceAddr:
    if_index: int = 0
    alias: str = ""
    description: str = ""
    ipv4: str = ""
    if_type: str = ""
    metric: int | None = None
    connected: bool = True
    kind: str = "physical"  # vpn | physical | virtual


@dataclass
class RouteJudgment:
    mode: str = "unknown"  # physical | split | full | leftover | missing | unknown
    dest_path: str = ""  # tunnel | physical | missing | unknown | ""
    tech: str = ""
    query_failed: bool = False
    leftover_confirmed: bool = False
    vpn_ips: list[str] = field(default_factory=list)
    physical_ips: list[str] = field(default_factory=list)
    default_via: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


def _mask_prefix_len(mask: str) -> int | None:
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
    except ValueError:
        return None


def _ip_in_network(ip: str, network: str, netmask: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(f"{network}/{netmask}", strict=False)
    except ValueError:
        return False


def _is_default_like(network: str, netmask: str) -> bool:
    """True for 0.0.0.0/0 and the common Full-Tunnel /1 pair."""
    if network == "0.0.0.0" and netmask == "0.0.0.0":
        return True
    if network in ("0.0.0.0", "128.0.0.0") and netmask == "128.0.0.0":
        return True
    return False


def _covers_all_internet(routes: Iterable[RouteEntry], vpn_ips: set[str]) -> bool:
    """VPN /0 or matching /1 pair covers the whole public Internet."""
    vpn_defaults = [
        r for r in routes if _is_default_like(r.network, r.netmask) and r.interface in vpn_ips
    ]
    if any(r.network == "0.0.0.0" and r.netmask == "0.0.0.0" for r in vpn_defaults):
        return True
    has_low = any(r.network == "0.0.0.0" and r.netmask == "128.0.0.0" for r in vpn_defaults)
    has_high = any(r.network == "128.0.0.0" and r.netmask == "128.0.0.0" for r in vpn_defaults)
    return has_low and has_high


def classify_adapter_kind(name: str, description: str = "") -> str:
    joined = f"{name} {description}".lower()
    if any(
        token in joined
        for token in (
            "f5 networks",
            "f5 vpn",
            "wan miniport (pppoe)",
            "wan miniport (pptp)",
            "wan miniport (l2tp)",
            "ppp adapter",
            "ras async",
        )
    ):
        return "vpn"
    if any(
        token in joined
        for token in ("vmware", "virtualbox", "hyper-v", "wsl", "vethernet", "loopback", "teredo", "isatap")
    ):
        return "virtual"
    return "physical"


def parse_interface_list(route_text: str) -> dict[int, str]:
    """Parse `route print` Interface List → {index: name}."""
    mapping: dict[int, str] = {}
    in_list = False
    for line in (route_text or "").splitlines():
        low = line.lower().strip()
        if low.startswith("interface list") or low.startswith("인터페이스 목록"):
            in_list = True
            continue
        if in_list and line.strip().startswith("="):
            if mapping:
                break
            continue
        if not in_list:
            continue
        match = re.match(r"^\s*(\d+)\.*\s*(.+?)\s*$", line)
        if match:
            mapping[int(match.group(1))] = match.group(2).strip()
    return mapping


def parse_net_ip_address(text: str) -> list[InterfaceAddr]:
    """Parse Get-NetIPAddress Format-Table / CSV-like output."""
    rows: list[InterfaceAddr] = []
    if not (text or "").strip():
        return rows
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # CSV (quoted aliases like "Ethernet, Port 1" must not split on commas)
    if lines and "IPAddress" in lines[0] and "," in lines[0]:
        for data in _parse_csv_rows(text):
            ip = data.get("IPAddress", "")
            if not _IP_RE.fullmatch(ip or ""):
                continue
            try:
                idx = int(data.get("InterfaceIndex") or data.get("ifIndex") or 0)
            except ValueError:
                idx = 0
            alias = data.get("InterfaceAlias") or data.get("Interface") or ""
            rows.append(
                InterfaceAddr(
                    if_index=idx,
                    alias=alias,
                    ipv4=ip,
                    kind=classify_adapter_kind(alias, ""),
                )
            )
        return rows
    # Format-Table: IPAddress InterfaceIndex InterfaceAlias ...
    for line in lines:
        ips = _IP_RE.findall(line)
        if not ips:
            continue
        idx_match = re.search(r"\b(\d{1,4})\b", line)
        idx = int(idx_match.group(1)) if idx_match else 0
        alias = ""
        parts = line.split()
        for i, part in enumerate(parts):
            if part == ips[0] and i + 2 < len(parts):
                # IP, Index, Alias...
                try:
                    idx = int(parts[i + 1])
                    alias = " ".join(parts[i + 2 :])
                except ValueError:
                    alias = " ".join(parts[i + 1 :])
                break
        rows.append(InterfaceAddr(if_index=idx, alias=alias, ipv4=ips[0], kind=classify_adapter_kind(alias, "")))
    return rows


def parse_net_ip_interface(text: str) -> dict[int, int]:
    """Parse Get-NetIPInterface → {ifIndex: InterfaceMetric}."""
    metrics: dict[int, int] = {}
    if not (text or "").strip():
        return metrics
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and "ifIndex" in lines[0] and "," in lines[0]:
        for data in _parse_csv_rows(text):
            try:
                idx = int(data.get("ifIndex") or data.get("InterfaceIndex") or 0)
                metric = int(data.get("InterfaceMetric") or 0)
            except ValueError:
                continue
            if idx:
                metrics[idx] = metric
        return metrics
    for line in lines:
        nums = re.findall(r"\b(\d+)\b", line)
        if len(nums) >= 2:
            try:
                metrics[int(nums[0])] = int(nums[-1])
            except ValueError:
                continue
    return metrics


def adapters_from_ipconfig(text: str) -> list[InterfaceAddr]:
    parsed, _errs = parse_ipconfig_all(text)
    out: list[InterfaceAddr] = []
    for item in parsed:
        kind = item.kind if item.kind else classify_adapter_kind(item.name, "")
        for ip in item.ipv4_addrs:
            out.append(
                InterfaceAddr(
                    alias=item.name,
                    description="",
                    ipv4=ip,
                    connected=item.connected,
                    kind=kind,
                )
            )
    return out


def _merge_interfaces(
    from_ipconfig: list[InterfaceAddr],
    from_netip: list[InterfaceAddr],
    metrics: dict[int, int],
    iface_names: dict[int, str],
    tunnel_ip: str = "",
) -> list[InterfaceAddr]:
    by_ip: dict[str, InterfaceAddr] = {}
    for row in from_ipconfig + from_netip:
        if not row.ipv4:
            continue
        prev = by_ip.get(row.ipv4)
        if prev is None:
            by_ip[row.ipv4] = row
        else:
            if not prev.if_index and row.if_index:
                prev.if_index = row.if_index
            if not prev.alias and row.alias:
                prev.alias = row.alias
            if prev.kind == "physical" and row.kind == "vpn":
                prev.kind = "vpn"
    for ip, row in by_ip.items():
        if tunnel_ip and ip == tunnel_ip:
            row.kind = "vpn"
        if row.if_index and row.if_index in metrics:
            row.metric = metrics[row.if_index]
        if row.if_index and row.if_index in iface_names and not row.alias:
            row.alias = iface_names[row.if_index]
        if row.alias:
            row.kind = classify_adapter_kind(row.alias, row.description) if row.kind != "vpn" else "vpn"
            if tunnel_ip and ip == tunnel_ip:
                row.kind = "vpn"
    return list(by_ip.values())


def select_route_for_destination(
    dest_ip: str,
    routes: list[RouteEntry],
    interfaces: list[InterfaceAddr],
) -> tuple[RouteEntry | None, str]:
    """Longest-prefix then lowest metric. Return (route, path_kind)."""
    if not dest_ip or not routes:
        return None, "missing" if routes is not None else "unknown"
    candidates: list[tuple[int, int, RouteEntry]] = []
    for route in routes:
        if not _ip_in_network(dest_ip, route.network, route.netmask):
            continue
        plen = _mask_prefix_len(route.netmask)
        if plen is None:
            continue
        try:
            metric = int(route.metric or "9999")
        except ValueError:
            metric = 9999
        # Prefer lower interface metric when known
        iface = next((i for i in interfaces if i.ipv4 == route.interface), None)
        if iface and iface.metric is not None:
            metric = metric + max(0, iface.metric)
        candidates.append((-plen, metric, route))
    if not candidates:
        return None, "missing"
    candidates.sort(key=lambda item: (item[0], item[1]))
    best = candidates[0][2]
    vpn_ips = {i.ipv4 for i in interfaces if i.kind == "vpn"}
    if best.interface in vpn_ips:
        return best, "tunnel"
    phys_ips = {i.ipv4 for i in interfaces if i.kind == "physical"}
    if best.interface in phys_ips:
        return best, "physical"
    return best, "physical"


def classify_tunnel_mode(
    routes: list[RouteEntry],
    interfaces: list[InterfaceAddr],
    *,
    tunnel_connected: bool | None,
    leftover_confirmed: bool = False,
) -> str:
    vpn_ips = {i.ipv4 for i in interfaces if i.kind == "vpn" and i.ipv4}
    phys_ips = {i.ipv4 for i in interfaces if i.kind == "physical" and i.ipv4}
    defaults = [r for r in routes if _is_default_like(r.network, r.netmask)]
    if not defaults and not routes:
        return "missing"
    if not defaults:
        # No default-like route — still may have specific prefixes only
        if any(r.interface in vpn_ips for r in routes):
            return "split"
        return "missing"

    vpn_full = _covers_all_internet(routes, vpn_ips)
    phys_default = any(
        r.network == "0.0.0.0" and r.netmask == "0.0.0.0" and r.interface in phys_ips for r in defaults
    )
    vpn_any_default = any(r.interface in vpn_ips for r in defaults)

    if tunnel_connected is False and vpn_any_default and leftover_confirmed:
        return "leftover"

    if vpn_full:
        return "full"
    if vpn_any_default and phys_default:
        return "split"
    if vpn_any_default and not phys_default:
        return "full"
    if any(r.interface in vpn_ips for r in routes) and phys_default:
        return "split"
    if phys_default:
        return "physical"
    return "unknown"


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _query_texts() -> tuple[str, str, str, str, bool]:
    """Return (route_text, ipconfig_text, netip_text, netif_text, query_failed)."""
    # Import at call time so fault-sim hooks can replace winproc.run_silent.
    from app.winproc import run_powershell_silent, run_silent

    failed = False
    route_text = ""
    ipconfig_text = ""
    netip_text = ""
    netif_text = ""
    try:
        r = run_silent(["route", "print"], timeout=15)
        route_text = _decode(r.stdout) + _decode(r.stderr)
        if r.returncode != 0 and not route_text.strip():
            failed = True
    except Exception:  # noqa: BLE001
        failed = True
    try:
        r = run_silent(["ipconfig", "/all"], timeout=15)
        ipconfig_text = _decode(r.stdout)
        if r.returncode != 0 and not ipconfig_text.strip():
            failed = True
    except Exception:  # noqa: BLE001
        failed = True
    try:
        r = run_powershell_silent(
            "Get-NetIPAddress -AddressFamily IPv4 | "
            "Select-Object IPAddress,InterfaceIndex,InterfaceAlias | ConvertTo-Csv -NoTypeInformation",
            timeout=20,
        )
        if r.returncode == 0:
            netip_text = _decode(r.stdout)
    except Exception:  # noqa: BLE001
        pass
    try:
        r = run_powershell_silent(
            "Get-NetIPInterface -AddressFamily IPv4 | "
            "Select-Object ifIndex,InterfaceAlias,InterfaceMetric,ConnectionState | ConvertTo-Csv -NoTypeInformation",
            timeout=20,
        )
        if r.returncode == 0:
            netif_text = _decode(r.stdout)
    except Exception:  # noqa: BLE001
        pass
    return route_text, ipconfig_text, netip_text, netif_text, failed


def _before_snapshot_vpn_routes() -> tuple[set[str], set[str], bool]:
    """Load VPN-connection-before snapshot if present. Returns (route_keys, dns, available)."""
    try:
        from pathlib import Path

        from app.net_snapshot import load_snapshot
        from app.paths import troubleshoot_dir

        from datetime import datetime

        from app.net_snapshot import _MAX_SESSION_GAP_SEC, current_snapshot_session_id

        before = load_snapshot(troubleshoot_dir() / "05_Comparison" / "snapshot_before.json")
        if before is None:
            return set(), set(), False
        if not before.session_id or before.session_id != current_snapshot_session_id():
            return set(), set(), False
        try:
            captured = datetime.strptime(before.captured_at, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return set(), set(), False
        age = (datetime.now() - captured).total_seconds()
        if age < 0 or age > _MAX_SESSION_GAP_SEC:
            return set(), set(), False
        keys = {f"{r.get('network')}/{r.get('netmask')}->{r.get('interface')}" for r in before.routes}
        dns = set(before.dns_servers or [])
        return keys, dns, True
    except Exception:  # noqa: BLE001
        return set(), set(), False


def judge_routes(
    *,
    dest_ip: str = "",
    tunnel_connected: bool | None = None,
    tunnel_ip: str = "",
    route_text: str | None = None,
    ipconfig_text: str | None = None,
    netip_text: str | None = None,
    netif_text: str | None = None,
) -> RouteJudgment:
    """Classify tunnel mode and optional destination path from Windows query texts."""
    query_failed = False
    if route_text is None or ipconfig_text is None:
        rt, ipc, nip, nif, failed = _query_texts()
        route_text = route_text if route_text is not None else rt
        ipconfig_text = ipconfig_text if ipconfig_text is not None else ipc
        netip_text = netip_text if netip_text is not None else nip
        netif_text = netif_text if netif_text is not None else nif
        query_failed = failed

    if query_failed or not (route_text or "").strip():
        return RouteJudgment(
            mode="unknown",
            dest_path="unknown" if dest_ip else "",
            tech=(route_text or "")[:500],
            query_failed=True,
            evidence=["route/ipconfig 조회 실패"],
        )

    routes, route_errs = parse_ipv4_routes(route_text)
    iface_names = parse_interface_list(route_text)
    from_ip = adapters_from_ipconfig(ipconfig_text or "")
    from_net = parse_net_ip_address(netip_text or "")
    metrics = parse_net_ip_interface(netif_text or "")
    interfaces = _merge_interfaces(from_ip, from_net, metrics, iface_names, tunnel_ip=tunnel_ip)

    if tunnel_ip and tunnel_ip not in {i.ipv4 for i in interfaces}:
        interfaces.append(
            InterfaceAddr(ipv4=tunnel_ip, alias="F5 PPP", kind="vpn", connected=True)
        )

    before_keys, before_dns, before_ok = _before_snapshot_vpn_routes()
    vpn_ips = {i.ipv4 for i in interfaces if i.kind == "vpn"}
    current_vpn_defaults = {
        f"{r.network}/{r.netmask}->{r.interface}"
        for r in routes
        if _is_default_like(r.network, r.netmask) and r.interface in vpn_ips
    }
    leftover_confirmed = False
    if tunnel_connected is False and current_vpn_defaults and before_ok:
        # Leftover only when before snapshot lacked these VPN default-like routes
        if current_vpn_defaults - before_keys:
            leftover_confirmed = True

    mode = classify_tunnel_mode(
        routes,
        interfaces,
        tunnel_connected=tunnel_connected,
        leftover_confirmed=leftover_confirmed,
    )
    if not routes and route_errs:
        mode = "missing"

    dest_path = ""
    if dest_ip:
        _best, dest_path = select_route_for_destination(dest_ip, routes, interfaces)

    defaults = [r for r in routes if _is_default_like(r.network, r.netmask)]
    tech_lines = [
        f"mode={mode}",
        f"vpn_ips={sorted(vpn_ips)}",
        f"defaults={len(defaults)}",
        f"dest_path={dest_path or '-'}",
        f"leftover_confirmed={leftover_confirmed}",
        f"before_snapshot={before_ok}",
    ]
    tech_lines.extend(f"{r.network}/{r.netmask} via {r.interface} m={r.metric}" for r in defaults[:6])

    try:
        parsed_adapters, _ = parse_ipconfig_all(ipconfig_text or "")
        current_dns = {d for a in parsed_adapters for d in a.dns_servers}
    except Exception:  # noqa: BLE001
        current_dns = set()
    if tunnel_connected is False and before_ok and current_dns - before_dns:
        tech_lines.append(f"dns_new_since_before={sorted(current_dns - before_dns)[:4]}")

    return RouteJudgment(
        mode=mode,
        dest_path=dest_path,
        tech="\n".join(tech_lines),
        query_failed=False,
        leftover_confirmed=leftover_confirmed,
        vpn_ips=sorted(vpn_ips),
        physical_ips=sorted({i.ipv4 for i in interfaces if i.kind == "physical"}),
        default_via=[r.interface for r in defaults],
        evidence=tech_lines,
    )
