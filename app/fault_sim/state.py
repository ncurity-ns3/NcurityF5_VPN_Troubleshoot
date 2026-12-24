"""Mutable simulated OS / Edge Client environment state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field


@dataclass
class EnvState:
    """Probe-facing environment. Recovery success mutates this in-place."""

    # Install / binaries
    edge_installed: bool = True
    edge_registered: bool = True
    edge_binary_present: bool = True
    missing_components: list[str] = field(default_factory=list)

    # Services: name -> (STATE, START_TYPE) e.g. ("RUNNING","AUTO")
    f5_ci_service: tuple[str, str] = ("RUNNING", "AUTO")
    f5_optional_services: dict[str, tuple[str, str]] = field(
        default_factory=lambda: {
            "F5FltSrv": ("RUNNING", "AUTO"),
            "F5TrafficSrv": ("RUNNING", "AUTO"),
            "F5PrelogonHelperService64": ("RUNNING", "DEMAND"),
        }
    )
    os_vpn_services: dict[str, tuple[str, str]] = field(
        default_factory=lambda: {
            "RasMan": ("RUNNING", "AUTO"),
            "TapiSrv": ("RUNNING", "AUTO"),
            "SstpSvc": ("RUNNING", "MANUAL"),
        }
    )

    # WAN Miniport: list of (type_name, status, instance_id)
    # status: Started | Error | Stopped
    wan_miniports: list[tuple[str, str, str]] = field(default_factory=list)
    wan_query_fail: bool = False
    wan_parse_fail: bool = False

    # Certs
    certs_present: bool = True
    cert_query_fail: bool = False
    sectigo_trust_error_evidence: bool = False

    # Install environment. Empty or idle values match a healthy PC.
    msi_service: tuple[str, str] = ("RUNNING", "AUTO")
    installer_busy: str = "idle"  # idle | busy | unknown
    pending_renames: list[tuple[str, str]] = field(default_factory=list)
    storage_problem: str = ""  # "" | temp | disk | unknown
    msi_event_text: str = ""
    app_event_text: str = ""
    security_event_text: str = ""
    process_running: bool | None = None
    # "" | denied | corrupt | unsigned | trust — empty uses the real installer search
    installer_access: str = ""
    selected_installer: str = ""

    # Network probes (VPN / public / internal)
    dns_vpn_ok: bool = True
    tcp_vpn_ok: bool = True
    tcp_vpn_mode: str = "ok"  # ok | refused | timeout | fail
    tls_vpn_ok: bool = True
    https_vpn_ok: bool = True
    https_vpn_timeout: bool = False

    dns_public_ok: bool = True
    tcp_public_ok: bool = True
    tcp_public_mode: str = "ok"
    tls_public_ok: bool = True
    https_public_ok: bool = True
    https_public_timeout: bool = False

    internal_dns_ok: bool = True
    internal_tcp_ok: bool = True
    internal_tcp_mode: str = "ok"
    internal_tls_ok: bool = True
    internal_https_ok: bool = True
    internal_https_timeout: bool = False

    # Shared HTTP status when HTTPS "succeeds" at transport layer (200/403/404/500)
    http_status: int = 200
    force_tcp_timeout: bool = False
    force_https_timeout: bool = False

    latency_dns_ms: float = 40.0
    latency_https_ms: float = 80.0

    # "" | inspection | hostname | verify_failed
    tls_cause: str = ""
    # "" | disconnected | missing — driver presence is separate from RAS/PPP display
    adapter_media: str = ""
    damaged_components: list[str] = field(default_factory=list)
    client_log_excerpt: str = ""
    # physical | split | full | leftover | missing | unknown | ""
    route_mode: str = ""
    icmp_ok: bool = True
    dest_path: str = ""
    tls_as_urlerror: bool = False
    latency_tcp_ms: float = 0.0

    # VPN tunnel
    vpn_connected: bool = False
    tunnel_probe_fail: bool = False

    # User proxy (Internet Settings registry key) and WinHTTP query
    proxy_enabled: bool = False
    proxy_server: str = ""
    proxy_query: str = ""  # "" | key_denied | value_denied
    winhttp_query_fail: bool = False

    # Privilege / timeouts / parse
    is_admin: bool = True
    command_timeouts: set[str] = field(default_factory=set)
    parse_fail_cmds: set[str] = field(default_factory=set)

    # Recovery behaviour for next recovery action(s)
    # success | fail | partial | persist | reboot | cancel
    recovery_outcome: str = "success"
    # When persist: which faults remain after "successful" command
    persist_faults: list[str] = field(default_factory=list)

    # VPN monitor tunnel state sequence (connected|disconnected|unknown)
    monitor_states: list[str] = field(default_factory=list)
    monitor_index: int = 0

    def clone(self) -> EnvState:
        return deepcopy(self)


_DEFAULT_WAN: list[tuple[str, str, str]] = [
    ("WAN Miniport (IKEv2)", "Started", "SWD\\MSRRAS\\ms_agilevpnminiport"),
    ("WAN Miniport (IP)", "Started", "SWD\\MSRRAS\\ms_ndiswanip"),
    ("WAN Miniport (IPv6)", "Started", "SWD\\MSRRAS\\ms_ndiswanipv6"),
    ("WAN Miniport (L2TP)", "Started", "SWD\\MSRRAS\\ms_l2tpminiport"),
    ("WAN Miniport (Network Monitor)", "Started", "SWD\\MSRRAS\\ms_ndiswanbh"),
    ("WAN Miniport (PPPOE)", "Started", "SWD\\MSRRAS\\ms_pppoeminiport"),
    ("WAN Miniport (PPTP)", "Started", "SWD\\MSRRAS\\ms_pptpminiport"),
    ("WAN Miniport (SSTP)", "Started", "SWD\\MSRRAS\\ms_sstpminiport"),
]


def healthy_state() -> EnvState:
    st = EnvState()
    st.wan_miniports = list(_DEFAULT_WAN)
    return st
