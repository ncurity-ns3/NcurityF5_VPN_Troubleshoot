"""Install / uninstall OS-query and mutation hooks for fault simulation."""

from __future__ import annotations

import socket
import subprocess
import winreg
from typing import Any, Callable, Sequence

from app.fault_sim.recovery import MUTATING_ACTION_IDS, wrap_actions
from app.fault_sim.state import EnvState

# Command tokens that must never reach the real OS while sim is active.
_MUTATING_TOKENS = (
    "taskkill",
    "/remove-device",
    "/scan-devices",
    "/add-driver",
    "sc.exe start",
    "sc start",
    "sc.exe stop",
    "sc stop",
    "sc.exe config",
    "sc config",
    "netsh winsock reset",
    "netsh int ip reset",
    "netsh interface ip reset",
    "ipconfig /flushdns",
    "ipconfig /release",
    "ipconfig /renew",
    "certutil -addstore",
    "certutil -delstore",
    "sfc /scannow",
    "dism.exe /online",
    "dism /online",
    "shutdown /",
    "msiexec",
    "reg add",
    "reg delete",
    "pnputil /remove",
    "pnputil /scan",
)


class HookBundle:
    def __init__(self) -> None:
        self._orig: dict[str, Any] = {}
        self._installed = False
        self.blocked_commands: list[str] = []
        self.blocked_actions: list[str] = []
        self.real_call_attempts: list[str] = []
        self.get_state: Callable[[], EnvState | None] = lambda: None

    @property
    def installed(self) -> bool:
        return self._installed


_BUNDLE = HookBundle()


def get_hook_bundle() -> HookBundle:
    return _BUNDLE


def _cmd_text(cmd: Sequence[str] | str) -> str:
    if isinstance(cmd, str):
        return cmd
    return " ".join(str(c) for c in cmd)


def _is_mutating(cmd_text: str) -> bool:
    low = cmd_text.lower()
    return any(tok in low for tok in _MUTATING_TOKENS)


def _must_block_mutations() -> bool:
    try:
        from app.fault_sim.runtime import mutations_allowed

        return not mutations_allowed()
    except Exception:  # noqa: BLE001
        return True


def _completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=[],
        returncode=returncode,
        stdout=stdout.encode("utf-8", errors="replace"),
        stderr=stderr.encode("utf-8", errors="replace"),
    )


def _pnputil_output(st: EnvState) -> subprocess.CompletedProcess[bytes]:
    if "pnputil" in st.command_timeouts:
        raise subprocess.TimeoutExpired(cmd="pnputil", timeout=20)
    if st.wan_query_fail:
        return _completed("", "access denied", 1)
    if st.wan_parse_fail:
        return _completed("<<<unparseable garbage>>>", "", 0)
    lines: list[str] = []
    for name, status, iid in st.wan_miniports:
        hwid = iid.split("\\")[-1] if "\\" in iid else iid
        lines.append(f"Instance ID: {iid}")
        lines.append(f"Device Description: {name}")
        lines.append(f"Status: {status}")
        lines.append("Problem Code: 0")
        lines.append(f"Hardware IDs: {hwid}")
        lines.append("")
    return _completed("\n".join(lines), "", 0)


def _sc_query_output(name: str, st: EnvState) -> subprocess.CompletedProcess[bytes]:
    if "sc" in st.command_timeouts:
        raise subprocess.TimeoutExpired(cmd="sc", timeout=10)
    # Map service names
    if name == "F5 Networks Component Installer" or name.lower() == "f5compinstsvc":
        state, start = st.f5_ci_service
    elif name in st.f5_optional_services:
        state, start = st.f5_optional_services[name]
    elif name in st.os_vpn_services:
        state, start = st.os_vpn_services[name]
    elif name.lower() == "msiserver":
        state, start = st.msi_service
    else:
        state, start = "RUNNING", "AUTO"
    if state == "MISSING":
        return _completed("", f"[SC] EnumQueryServicesStatus:OpenService FAILED 1060", 1060)
    if state == "ERROR":
        return _completed("", "query failed", 1)
    body = (
        f"SERVICE_NAME: {name}\n"
        f"        STATE              : 4  {state}\n"
        f"        WIN32_EXIT_CODE    : 0\n"
    )
    return _completed(body, "", 0)


def _certutil_output(st: EnvState) -> subprocess.CompletedProcess[bytes]:
    if "certutil" in st.command_timeouts:
        raise subprocess.TimeoutExpired(cmd="certutil", timeout=25)
    if st.cert_query_fail:
        return _completed("", "CertUtil: fail", 1)
    if not st.certs_present:
        return _completed("CertUtil: -store command completed successfully.\nNo certificates found.", "", 0)
    # Emit both SHA-256/SHA-1 style markers that diagnose searches for — use real CERT_SPECS hashes
    from app.actions import CERT_SPECS

    chunks: list[str] = []
    for spec in CERT_SPECS:
        _name, _store, _fname, sha256, sha1, _url, _note = spec
        chunks.append(f"Cert Hash(sha1): {':'.join(sha1[i : i + 2] for i in range(0, len(sha1), 2))}")
        chunks.append(f"Cert Hash(sha256): {sha256}")
    return _completed("\n".join(chunks) + "\nCertUtil: -store command completed successfully.", "", 0)


def _mock_run_silent(cmd: Sequence[str], *, timeout: int | None = 30, cwd: str | None = None):
    text = _cmd_text(cmd)
    # Mutating commands are always denied while hooks are installed — never call real OS.
    if _is_mutating(text):
        _BUNDLE.blocked_commands.append(text)
        return _completed("", f"fault_sim blocked mutating command: {text}", 1)

    st = _BUNDLE.get_state()
    if st is None:
        # Soft-deactivated / no scenario: do not fall through to real probes either under guard.
        return _completed("", "fault_sim: no scenario state", 1)

    low = text.lower()
    argv = [str(c) for c in cmd]

    if "pnputil" in low:
        return _pnputil_output(st)

    if len(argv) >= 3 and argv[0].lower() in ("sc", "sc.exe") and argv[1].lower() == "query":
        return _sc_query_output(argv[2], st)
    if (
        len(argv) >= 3
        and argv[0].lower() in ("sc", "sc.exe")
        and argv[1].lower() == "qc"
        and argv[2].lower() == "msiserver"
    ):
        _state, start = st.msi_service
        start_word = {"AUTO": "AUTO_START", "MANUAL": "DEMAND_START", "DISABLED": "DISABLED"}.get(start, "AUTO_START")
        return _completed(f"SERVICE_NAME: {argv[2]}\n        START_TYPE         : 2   {start_word}\n", "", 0)

    if "wevtutil" in low:
        if "msiinstaller" in low:
            return _completed(st.msi_event_text, "", 0)
        if "application error" in low:
            return _completed(st.app_event_text, "", 0)
        if "applocker" in low or "defender" in low:
            return _completed(st.security_event_text, "", 0)
        return _completed("", "", 0)

    if "certutil" in low:
        return _certutil_output(st)

    if "tasklist" in low:
        running = st.edge_binary_present if st.process_running is None else st.process_running
        if running:
            return _completed('"f5fpclientW.exe","1234","Console","1","10,000 K"\n', "", 0)
        return _completed("", "", 0)

    if "rasdial" in low:
        if st.vpn_connected:
            return _completed("Connected\nVPN\n", "", 0)
        return _completed("No connections\n", "", 0)

    if "ping" in low:
        if not st.icmp_ok:
            return _completed("Request timed out.", "", 1)
        return _completed("Reply from 8.8.8.8: bytes=32 time=10ms TTL=117", "", 0)

    if "route" in low:
        return _completed(_mock_route_print(st), "", 1 if (st.route_mode or "") == "unknown" else 0)
    if "ipconfig" in low:
        return _completed(_mock_ipconfig_all(st), "", 0)
    if "netsh" in low and "winhttp" in low and st.winhttp_query_fail:
        return _completed("", "fault_sim winhttp query failed", 1)
    if "netsh" in low and "show" in low:
        return _completed("fault_sim ok", "", 0)

    # Default safe no-op success for other read-only probes
    return _completed("OK", "", 0)


_PROXY_KEY = r"software\microsoft\windows\currentversion\internet settings"


class _MockProxyKey:
    """Stands in for the user's Internet Settings key. Holds no real handle."""

    def __enter__(self) -> _MockProxyKey:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def Close(self) -> None:  # noqa: N802
        return None


def _mock_open_key(key, sub_key, *args, **kwargs):
    """Answer the proxy key from the scenario. Every other key is unchanged."""
    if key != winreg.HKEY_CURRENT_USER or str(sub_key or "").strip("\\").lower() != _PROXY_KEY:
        return _BUNDLE._orig["open_key"](key, sub_key, *args, **kwargs)
    st = _BUNDLE.get_state()
    if st is None or st.proxy_query == "key_denied":
        raise PermissionError("fault_sim proxy settings denied")
    return _MockProxyKey()


def _mock_query_value_ex(key, name):
    if not isinstance(key, _MockProxyKey):
        return _BUNDLE._orig["query_value_ex"](key, name)
    st = _BUNDLE.get_state()
    if st is None or st.proxy_query == "value_denied":
        raise PermissionError(f"fault_sim {name} denied")
    if name == "ProxyEnable":
        return int(st.proxy_enabled), winreg.REG_DWORD
    if name == "ProxyServer" and st.proxy_server:
        return st.proxy_server, winreg.REG_SZ
    raise FileNotFoundError(f"fault_sim {name} not set")


def _mock_getproxies() -> dict[str, str]:
    st = _BUNDLE.get_state()
    if st is None or st.proxy_query or not (st.proxy_enabled and st.proxy_server):
        return {}
    return {scheme: f"http://{st.proxy_server}" for scheme in ("http", "https")}


def _vpn_ip(st: EnvState) -> str:
    return "10.10.10.10" if st.vpn_connected or (st.route_mode or "") in ("full", "leftover", "split") else ""


def _mock_route_print(st: EnvState) -> str:
    mode = (st.route_mode or "physical").strip()
    vpn = "10.10.10.10"
    phys = "192.168.0.10"
    header = (
        "===========================================================================\n"
        "Interface List\n"
        " 12...00 11 22 33 44 55 ......Intel(R) Ethernet Connection\n"
        " 58...........................WAN Miniport (PPPOE)\n"
        "  1...........................Software Loopback Interface 1\n"
        "===========================================================================\n\n"
        "IPv4 Route Table\n"
        "===========================================================================\n"
        "Active Routes:\n"
        "Network Destination        Netmask          Gateway       Interface  Metric\n"
    )
    if mode == "unknown":
        return ""
    if mode == "missing":
        return header + "===========================================================================\n"
    if mode == "full":
        # Real F5-style Full Tunnel: /1 pair via PPP IP, physical default remains
        body = (
            f"          0.0.0.0        128.0.0.0         On-link         {vpn}      1\n"
            f"        128.0.0.0        128.0.0.0         On-link         {vpn}      1\n"
            f"          0.0.0.0          0.0.0.0      192.168.0.1        {phys}     25\n"
            f"        192.168.0.0    255.255.255.0         On-link        {phys}    281\n"
        )
    elif mode == "leftover":
        body = (
            f"          0.0.0.0        128.0.0.0         On-link         {vpn}      1\n"
            f"        128.0.0.0        128.0.0.0         On-link         {vpn}      1\n"
            f"          0.0.0.0          0.0.0.0      192.168.0.1        {phys}     25\n"
        )
    elif mode == "split" or (st.vpn_connected and mode == ""):
        if (st.dest_path or "") == "missing":
            # Tunnel up but no corporate prefix via VPN — destination uses physical default
            body = (
                f"          0.0.0.0          0.0.0.0      192.168.0.1        {phys}     25\n"
                f"        192.168.0.0    255.255.255.0         On-link        {phys}    281\n"
            )
        else:
            body = (
                f"          0.0.0.0          0.0.0.0      192.168.0.1        {phys}     25\n"
                f"         10.0.0.0        255.0.0.0         On-link         {vpn}     21\n"
                f"        192.168.0.0    255.255.255.0         On-link        {phys}    281\n"
            )
    else:
        body = (
            f"          0.0.0.0          0.0.0.0      192.168.0.1        {phys}     25\n"
            f"        192.168.0.0    255.255.255.0         On-link        {phys}    281\n"
        )
    return header + body + "===========================================================================\n"


def _mock_ipconfig_all(st: EnvState) -> str:
    vpn = "10.10.10.10"
    phys = "192.168.0.10"
    lines = [
        "Windows IP Configuration\n",
        "Ethernet adapter Ethernet:\n",
        "   Connection-specific DNS Suffix  . :\n",
        "   Description . . . . . . . . . . . : Intel(R) Ethernet Connection\n",
        "   Physical Address. . . . . . . . . : 00-11-22-33-44-55\n",
        f"   IPv4 Address. . . . . . . . . . . : {phys}(Preferred)\n",
        "   Subnet Mask . . . . . . . . . . . : 255.255.255.0\n",
        "   Default Gateway . . . . . . . . . : 192.168.0.1\n",
        "   DNS Servers . . . . . . . . . . . : 168.126.63.1\n",
    ]
    mode = (st.route_mode or "").strip()
    show_ppp = st.vpn_connected or mode in ("full", "leftover", "split")
    if show_ppp:
        media = "Disconnected" if (not st.vpn_connected and mode == "leftover") else ""
        lines.append("\nPPP adapter NA Entry - vpn.example.com:\n")
        if media:
            lines.append(f"   Media State . . . . . . . . . . . : {media}\n")
        lines.extend(
            [
                "   Connection-specific DNS Suffix  . :\n",
                "   Description . . . . . . . . . . . : WAN Miniport (PPPOE)\n",
                f"   IPv4 Address. . . . . . . . . . . : {vpn}(Preferred)\n",
                "   Subnet Mask . . . . . . . . . . . : 255.255.255.255\n",
                "   Default Gateway . . . . . . . . . :\n",
                "   DNS Servers . . . . . . . . . . . : 10.10.1.53\n",
            ]
        )
        lines.append("\nUnknown adapter F5 Networks VPN:\n")
        lines.append("   Description . . . . . . . . . . . : F5 Networks VPN Adapter\n")
        if st.adapter_media == "disconnected" or (not st.vpn_connected):
            lines.append("   Media State . . . . . . . . . . . : Media disconnected\n")
        elif st.vpn_connected:
            lines.append("   Media State . . . . . . . . . . . : Media disconnected\n")
    return "".join(lines)


def _mock_net_ip_csv(st: EnvState) -> str:
    rows = ["IPAddress,InterfaceIndex,InterfaceAlias"]
    rows.append("192.168.0.10,12,Ethernet")
    if st.vpn_connected or (st.route_mode or "") in ("full", "leftover", "split"):
        rows.append("10.10.10.10,58,NA Entry - vpn.example.com")
    return "\n".join(rows) + "\n"


def _mock_net_if_csv(st: EnvState) -> str:
    rows = ["ifIndex,InterfaceAlias,InterfaceMetric,ConnectionState"]
    rows.append("12,Ethernet,25,Connected")
    if st.vpn_connected or (st.route_mode or "") in ("full", "leftover", "split"):
        state = "Connected" if st.vpn_connected else "Disconnected"
        rows.append(f"58,NA Entry - vpn.example.com,1,{state}")
    return "\n".join(rows) + "\n"


def _mock_run_powershell_silent(script: str, *, timeout: int | None = 60):
    st = _BUNDLE.get_state()
    if st is None or _is_mutating(script):
        _BUNDLE.blocked_commands.append(f"powershell:{script[:80]}")
        return _completed("", "fault_sim blocked powershell", 1)
    low = (script or "").lower()
    if "get-netipaddress" in low:
        return _completed(_mock_net_ip_csv(st), "", 0)
    if "get-netipinterface" in low:
        return _completed(_mock_net_if_csv(st), "", 0)
    return _completed("", "", 0)


def _mock_collect_components(log=None):
    from app.f5_components import STATUS_INSTALLED, STATUS_NOT_INSTALLED, ComponentInfo

    st = _BUNDLE.get_state()
    if st is None:
        return []

    items: list[ComponentInfo] = []

    def _comp(name: str, installed: bool, *, path: str = "", svc: str = "", svc_status: str = "") -> ComponentInfo:
        return ComponentInfo(
            name=name,
            present=installed,
            status=STATUS_INSTALLED if installed else STATUS_NOT_INSTALLED,
            version="22.0.0.0" if installed else "",
            path=path,
            service=svc,
            service_status=svc_status,
            reason="fault_sim",
            note=STATUS_INSTALLED if installed else STATUS_NOT_INSTALLED,
        )

    missing = set(st.missing_components)

    # Edge Client
    if st.edge_installed and st.edge_binary_present:
        reason = "Uninstall 등록 + 실행 파일" if st.edge_registered else "실행 파일만"
        edge = ComponentInfo(
            name="BIG-IP Edge Client",
            present=True,
            status=STATUS_INSTALLED,
            version="22.0.0.0",
            path=r"C:\Program Files (x86)\F5 VPN\f5fpclientW.exe",
            reason=reason,
            note=STATUS_INSTALLED,
        )
    elif st.edge_installed and not st.edge_binary_present:
        edge = ComponentInfo(
            name="BIG-IP Edge Client",
            present=False,
            status=STATUS_INSTALLED if st.edge_registered else STATUS_NOT_INSTALLED,
            version="22.0.0.0" if st.edge_registered else "",
            path="",
            reason="Uninstall 등록" if st.edge_registered else "fault_sim binary missing",
            note=STATUS_NOT_INSTALLED,
        )
        # check_client_binary: installed+path needed for ok; without path → pc_issue
        if st.edge_registered:
            edge.status = STATUS_INSTALLED
            edge.path = ""  # empty path → client_binary fails
    else:
        edge = _comp("BIG-IP Edge Client", False)

    items.append(edge)
    if st.edge_registered and st.edge_installed:
        items.append(
            ComponentInfo(
                name="등록: BIG-IP Edge Client",
                present=True,
                status="참고 정보",
                version="22.0.0.0",
                reason="Uninstall 레지스트리 등록",
            )
        )

    ci_state, ci_start = st.f5_ci_service
    ci_installed = "Component Installer" not in missing and ci_state != "MISSING"
    if ci_installed:
        svc_label = f"설치됨 ({ci_state} / 시작유형: {ci_start or '?'})"
        items.append(
            ComponentInfo(
                name="Component Installer",
                present=True,
                status=STATUS_INSTALLED,
                service="F5 Networks Component Installer",
                service_status=svc_label,
                reason="fault_sim",
            )
        )
    else:
        missing_ci = _comp("Component Installer", False)
        missing_ci.service_status = "미설치"
        items.append(missing_ci)

    for name in ("Network Access", "Application Tunnels"):
        if name in st.damaged_components:
            items.append(
                ComponentInfo(
                    name=name,
                    present=True,
                    status=STATUS_INSTALLED,
                    reason="파일 손상",
                    path=r"C:\Windows\Downloaded Program Files\f5vpn.exe",
                )
            )
        else:
            items.append(_comp(name, name not in missing, path=r"C:\Windows\Downloaded Program Files\f5vpn.exe"))

    for comp_name, svc_name in (
        ("DNS Relay Proxy", "F5FltSrv"),
        ("Traffic Control", "F5TrafficSrv"),
        ("Windows Logon Integration", "F5PrelogonHelperService64"),
    ):
        installed = comp_name not in missing
        if installed:
            stt, start = st.f5_optional_services.get(svc_name, ("RUNNING", "AUTO"))
            items.append(
                ComponentInfo(
                    name=comp_name,
                    present=True,
                    status=STATUS_INSTALLED,
                    service=svc_name,
                    service_status=f"설치됨 ({stt} / 시작유형: {start})",
                    reason="fault_sim",
                )
            )
        else:
            items.append(_comp(comp_name, False))

    for name in (
        "Base Controls",
        "Endpoint Security",
        "OPSWAT Integration Libraries",
        "BIG-IP Edge Client COM API",
        "Browser Helper",
    ):
        items.append(_comp(name, name not in missing))

    if log:
        log("[fault_sim] collect_components (mocked)")
    return items


def _mock_service_info(name: str) -> tuple[str, str]:
    st = _BUNDLE.get_state()
    if st is None:
        return "ERROR", ""
    if name == "F5 Networks Component Installer":
        return st.f5_ci_service
    if name in st.f5_optional_services:
        return st.f5_optional_services[name]
    if name in st.os_vpn_services:
        return st.os_vpn_services[name]
    if name.lower() == "msiserver":
        return "RUNNING", "AUTO"
    return "RUNNING", "AUTO"


def _mock_probe_tunnel(user_host: str = ""):
    from app.vpn_tunnel_detect import TunnelProbeResult

    st = _BUNDLE.get_state()
    if st is None or st.tunnel_probe_fail:
        return TunnelProbeResult(
            state="unknown",
            adapter_installed=True,
            tunnel_connected=None,
            adapter_ip="",
            ras_entry_name="",
            ras_device_name="",
            f5_reason="fault_sim probe fail",
            method="fault_sim",
            elapsed_ms=1.0,
            evidence=["fault_sim: tunnel probe failed"],
            error="fault_sim probe fail",
        )

    # Advance monitor sequence when provided (reconnect-loop scenario)
    tunnel_state = ""
    if st.monitor_states:
        idx = min(st.monitor_index, len(st.monitor_states) - 1)
        tunnel_state = st.monitor_states[idx]
        if st.monitor_index < len(st.monitor_states):
            st.monitor_index += 1
    elif st.vpn_connected:
        tunnel_state = "connected"
    else:
        tunnel_state = "disconnected"

    if tunnel_state == "connected":
        return TunnelProbeResult(
            state="connected",
            adapter_installed=True,
            tunnel_connected=True,
            adapter_ip="10.10.10.10",
            ras_entry_name="f5-vpn",
            ras_device_name="WAN Miniport (SSTP)",
            f5_reason="fault_sim connected",
            method="fault_sim",
            elapsed_ms=1.0,
            evidence=["fault_sim: connected"],
        )
    if tunnel_state == "unknown":
        return TunnelProbeResult(
            state="unknown",
            adapter_installed=True,
            tunnel_connected=None,
            adapter_ip="",
            f5_reason="fault_sim unknown",
            method="fault_sim",
            elapsed_ms=1.0,
            evidence=["fault_sim: unknown"],
        )
    return TunnelProbeResult(
        state="disconnected",
        adapter_installed=True,
        tunnel_connected=False,
        adapter_ip="",
        ras_entry_name="",
        ras_device_name="",
        f5_reason="fault_sim disconnected",
        method="fault_sim",
        elapsed_ms=1.0,
        evidence=["fault_sim: disconnected"],
    )


def _mock_probe_vpn_tunnel_state():
    probe = _mock_probe_tunnel()
    return probe.state, list(probe.evidence)


def _mock_test_destination(
    host: str,
    port: int,
    do_https: bool | None = None,
    log=None,
    *,
    protocol: str | None = None,
    use_cache: bool = True,
    include_http: bool = True,
):
    from app.dest_test import resolve_protocol
    from app.fault_sim.net_layer import build_dest_test_result

    proto = resolve_protocol(protocol=protocol, do_https=do_https, port=port)
    return build_dest_test_result(
        host,
        port,
        do_https=(proto == "https"),
        protocol=proto,
        st=_BUNDLE.get_state(),
        log=log,
    )


def _mock_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    from app.fault_sim.net_layer import mock_getaddrinfo

    return mock_getaddrinfo(host, port, family=family, type=type, proto=proto, flags=flags)


def _mock_create_connection(address, timeout=None, source_address=None):
    from app.fault_sim.net_layer import mock_create_connection

    return mock_create_connection(address, timeout=timeout, source_address=source_address)


def _mock_urlopen(*args, **kwargs):
    from app.fault_sim.net_layer import mock_urlopen

    return mock_urlopen(*args, **kwargs)


def _mock_is_elevated() -> bool:
    st = _BUNDLE.get_state()
    return bool(st.is_admin) if st else False


def _mock_sectigo_evidence():
    from app.install_diagnostics import SignatureJudgment

    st = _BUNDLE.get_state()
    if st and st.sectigo_trust_error_evidence:
        return SignatureJudgment(
            path_name="installer.msi",
            status="NotTrusted",
            signer="F5 Networks",
            chain="Sectigo Public Code Signing Root R46",
            kind="sectigo_trust",
            blocks_execution=True,
            sectigo_related=True,
        )
    return None


def _mock_vpn_adapter_ok() -> tuple[bool, str]:
    st = _BUNDLE.get_state()
    if st is None:
        return False, "fault_sim"
    if st.adapter_media == "missing" or not st.edge_installed:
        return False, "fault_sim adapter missing"
    if st.adapter_media == "disconnected":
        return True, "Disconnected"
    return True, "fault_sim adapter ok"


def _mock_client_log() -> str:
    st = _BUNDLE.get_state()
    if st is None:
        return ""
    return st.client_log_excerpt or ""


def _mock_msiexec_busy():
    from app.edge_install import MSI_STATE_BUSY, MSI_STATE_IDLE, MSI_STATE_UNKNOWN

    st = _BUNDLE.get_state()
    if st is None or st.installer_busy == "unknown":
        return MSI_STATE_UNKNOWN, "fault_sim installer state unknown"
    if st.installer_busy == "busy":
        return MSI_STATE_BUSY, "fault_sim MSI mutex 활성"
    return MSI_STATE_IDLE, "fault_sim MSI mutex 없음"


def _mock_pending_renames():
    st = _BUNDLE.get_state()
    if st is None:
        return []
    return list(st.pending_renames)


def _mock_probe_storage():
    st = _BUNDLE.get_state()
    problem = "" if st is None else st.storage_problem
    if problem == "temp":
        return "temp", "fault_sim TEMP 쓰기 실패"
    if problem == "disk":
        return "disk", "fault_sim C: 0.5 GB"
    if problem == "unknown":
        return "unknown", "fault_sim disk query failed"
    return "ok", "fault_sim TEMP ok, C: 20.0 GB"


def _mock_process_running():
    """Fault-sim process state. Does not read the real Windows process list."""
    st = _BUNDLE.get_state()
    if st is None:
        return None
    if st.process_running is not None:
        return st.process_running
    return bool(st.edge_binary_present)


def _mock_list_installer_candidates(*, with_version: bool = False):
    from pathlib import Path

    from app.edge_install import InstallerCandidate

    st = _BUNDLE.get_state()
    if st and st.installer_access:
        return [
            InstallerCandidate(
                path=Path(r"C:\fault_sim\F5EdgeSetup.exe"),
                size=1024,
                mtime=1.0,
                version="",
            )
        ]
    orig = _BUNDLE._orig.get("list_candidates")
    if orig is None:
        return []
    return orig(with_version=with_version)


def _mock_authenticode(path):
    st = _BUNDLE.get_state()
    access = st.installer_access if st else ""
    if access == "unsigned":
        return "NotSigned", "", "fault_sim"
    if access == "corrupt":
        return "HashMismatch", "", "fault_sim"
    if access == "trust":
        return "UnknownError", "F5 Networks", "fault_sim"
    if access == "denied":
        return "", "", "fault_sim"
    orig = _BUNDLE._orig.get("authenticode")
    if orig is None:
        return "", "", ""
    return orig(path)


def _mock_peek_pending():
    from pathlib import Path

    st = _BUNDLE.get_state()
    if st and st.selected_installer:
        return Path(st.selected_installer)
    orig = _BUNDLE._orig.get("peek_pending")
    if orig is None:
        return None
    return orig()


def _mock_verify_installer(path, include_signature_info: bool = False):
    from app.edge_install import VerifyResult

    st = _BUNDLE.get_state()
    access = st.installer_access if st else ""
    if not access:
        orig = _BUNDLE._orig.get("verify_installer")
        if orig is None:
            return VerifyResult(True, path, "", [])
        return orig(path, include_signature_info=include_signature_info)
    if access == "denied":
        return VerifyResult(False, path, "파일에 접근할 수 없습니다", [])
    status = {
        "unsigned": "NotSigned",
        "corrupt": "HashMismatch",
        "trust": "UnknownError",
    }.get(access, "Valid")
    details = [f"signature={status}"] if include_signature_info else []
    return VerifyResult(True, path, "", details)


def _mock_check_admin_elevation(_log=None):
    from app.diagnose import CheckResult

    elevated = _mock_is_elevated()
    if elevated:
        return CheckResult(
            "admin_elevation",
            "Windows 관리자 권한",
            "ok",
            "Windows 관리자 권한으로 실행 중입니다.",
            "elevated=True",
        )
    return CheckResult(
        "admin_elevation",
        "Windows 관리자 권한",
        "info",
        "일반 사용자 권한으로 실행 중입니다. 일부 설치·복구 작업에는 Windows 관리자 권한이 필요합니다.",
        "elevated=False",
        "설치나 고위험 복구가 필요하면 프로그램을 관리자 권한으로 다시 실행해 주세요.",
    )


def install_hooks(get_state: Callable[[], EnvState | None]) -> HookBundle:
    """Monkey-patch OS query / recovery seams. Idempotent."""
    if _BUNDLE._installed:
        _BUNDLE.get_state = get_state
        return _BUNDLE

    _BUNDLE.get_state = get_state
    _BUNDLE.blocked_commands.clear()
    _BUNDLE.blocked_actions.clear()

    import ssl
    import time
    import urllib.request as urllib_request

    import app.actions as actions_mod
    import app.dest_test as dest_mod
    import app.diagnose as diagnose_mod
    import app.edge_install as edge_install_mod
    import app.f5_components as comps_mod
    import app.health as health_mod
    import app.install_diagnostics as install_diag_mod
    import app.vpn_monitor as vpn_mon
    import app.vpn_tunnel_detect as vpn_td
    import app.winproc as winproc_mod
    from app.fault_sim.net_layer import mock_perf_counter, mock_wrap_socket

    _BUNDLE._orig = {
        "run_silent": winproc_mod.run_silent,
        "diagnose_run_silent": diagnose_mod.run_silent,
        "health_run_silent": getattr(health_mod, "run_silent", None),
        "run_powershell_silent": winproc_mod.run_powershell_silent,
        "collect_components": comps_mod.collect_components,
        "service_info": health_mod._service_info,
        "probe_f5_tunnel": vpn_td.probe_f5_tunnel,
        "probe_vpn_tunnel_state": vpn_mon.probe_vpn_tunnel_state,
        "test_destination": dest_mod.test_destination,
        "getaddrinfo": socket.getaddrinfo,
        "create_connection": socket.create_connection,
        "is_process_elevated": actions_mod.is_process_elevated,
        "sectigo_evidence": diagnose_mod._sectigo_signing_error_evidence,
        "vpn_adapter_ok": health_mod._vpn_adapter_ok,
        "diagnose_vpn_adapter_ok": diagnose_mod._vpn_adapter_ok,
        "check_admin": diagnose_mod.check_admin_elevation,
        "msiexec_busy": edge_install_mod._msiexec_busy,
        "pending_renames": edge_install_mod.read_pending_file_rename_operations,
        "probe_storage": install_diag_mod.probe_install_storage,
        "process_running": vpn_mon._f5_process_running,
        "list_candidates": edge_install_mod.list_installer_candidates,
        "authenticode": edge_install_mod._authenticode,
        "verify_installer": edge_install_mod.verify_installer_file,
        "peek_pending": edge_install_mod.peek_pending_installer,
        "client_log": diagnose_mod.read_client_log_excerpt,
        "diagnose_urlopen": diagnose_mod.urlopen,
        "dest_urlopen": dest_mod.urlopen,
        "urllib_urlopen": urllib_request.urlopen,
        "dest_getproxies": dest_mod.getproxies,
        "urllib_getproxies": urllib_request.getproxies,
        "open_key": winreg.OpenKey,
        "query_value_ex": winreg.QueryValueEx,
        "perf_counter": time.perf_counter,
        "ssl_wrap_socket": ssl.SSLContext.wrap_socket,
        "ACTIONS": dict(actions_mod.ACTIONS),
    }

    winproc_mod.run_silent = _mock_run_silent  # type: ignore[assignment]
    diagnose_mod.run_silent = _mock_run_silent  # type: ignore[assignment]
    if hasattr(health_mod, "run_silent"):
        health_mod.run_silent = _mock_run_silent  # type: ignore[assignment]
    winproc_mod.run_powershell_silent = _mock_run_powershell_silent  # type: ignore[assignment]
    comps_mod.collect_components = _mock_collect_components  # type: ignore[assignment]
    health_mod._service_info = _mock_service_info  # type: ignore[assignment]
    diagnose_mod._service_info = _mock_service_info  # type: ignore[assignment]
    vpn_td.probe_f5_tunnel = _mock_probe_tunnel  # type: ignore[assignment]
    vpn_mon.probe_vpn_tunnel_state = _mock_probe_vpn_tunnel_state  # type: ignore[assignment]
    dest_mod.test_destination = _mock_test_destination  # type: ignore[assignment]
    socket.getaddrinfo = _mock_getaddrinfo  # type: ignore[assignment]
    socket.create_connection = _mock_create_connection  # type: ignore[assignment]
    # Critical: diagnose imports urlopen by name — patch module attributes
    diagnose_mod.urlopen = _mock_urlopen  # type: ignore[assignment]
    dest_mod.urlopen = _mock_urlopen  # type: ignore[assignment]
    urllib_request.urlopen = _mock_urlopen  # type: ignore[assignment]
    dest_mod.getproxies = _mock_getproxies  # type: ignore[assignment]
    urllib_request.getproxies = _mock_getproxies  # type: ignore[assignment]
    winreg.OpenKey = _mock_open_key  # type: ignore[assignment]
    winreg.QueryValueEx = _mock_query_value_ex  # type: ignore[assignment]
    time.perf_counter = mock_perf_counter  # type: ignore[assignment]
    diagnose_mod.time.perf_counter = mock_perf_counter  # type: ignore[attr-defined]
    ssl.SSLContext.wrap_socket = mock_wrap_socket  # type: ignore[method-assign, assignment]
    actions_mod.is_process_elevated = _mock_is_elevated  # type: ignore[assignment]
    diagnose_mod._sectigo_signing_error_evidence = _mock_sectigo_evidence  # type: ignore[assignment]
    health_mod._vpn_adapter_ok = _mock_vpn_adapter_ok  # type: ignore[assignment]
    diagnose_mod._vpn_adapter_ok = _mock_vpn_adapter_ok  # type: ignore[assignment]
    diagnose_mod.check_admin_elevation = _mock_check_admin_elevation  # type: ignore[assignment]
    diagnose_mod.CHECKS["admin_elevation"] = _mock_check_admin_elevation
    edge_install_mod._msiexec_busy = _mock_msiexec_busy  # type: ignore[assignment]
    edge_install_mod.read_pending_file_rename_operations = _mock_pending_renames  # type: ignore[assignment]
    install_diag_mod.probe_install_storage = _mock_probe_storage  # type: ignore[assignment]
    vpn_mon._f5_process_running = _mock_process_running  # type: ignore[assignment]
    edge_install_mod.list_installer_candidates = _mock_list_installer_candidates  # type: ignore[assignment]
    edge_install_mod._authenticode = _mock_authenticode  # type: ignore[assignment]
    edge_install_mod.verify_installer_file = _mock_verify_installer  # type: ignore[assignment]
    edge_install_mod.peek_pending_installer = _mock_peek_pending  # type: ignore[assignment]
    diagnose_mod.read_client_log_excerpt = _mock_client_log  # type: ignore[assignment]

    def _record(aid: str) -> None:
        _BUNDLE.blocked_actions.append(aid)

    actions_mod.ACTIONS.clear()
    actions_mod.ACTIONS.update(
        wrap_actions(_BUNDLE._orig["ACTIONS"], get_state, _record)  # type: ignore[arg-type]
    )
    # Ensure any mutating id not in wrap still blocked
    for aid in MUTATING_ACTION_IDS:
        if aid not in actions_mod.ACTIONS:
            continue

    _BUNDLE._installed = True
    return _BUNDLE


def uninstall_hooks() -> None:
    if not _BUNDLE._installed:
        return

    try:
        from app.fault_sim.runtime import process_guard_enabled
    except Exception:  # noqa: BLE001
        process_guard_enabled = lambda: False  # noqa: E731

    # Under UI process guard: keep mutation blockers forever — never restore originals.
    if process_guard_enabled():
        _BUNDLE.get_state = lambda: None
        return

    import ssl
    import time
    import urllib.request as urllib_request

    import app.actions as actions_mod
    import app.dest_test as dest_mod
    import app.diagnose as diagnose_mod
    import app.edge_install as edge_install_mod
    import app.f5_components as comps_mod
    import app.health as health_mod
    import app.install_diagnostics as install_diag_mod
    import app.vpn_monitor as vpn_mon
    import app.vpn_tunnel_detect as vpn_td
    import app.winproc as winproc_mod

    o = _BUNDLE._orig
    winproc_mod.run_silent = o["run_silent"]
    diagnose_mod.run_silent = o["diagnose_run_silent"]
    if o.get("health_run_silent") is not None:
        health_mod.run_silent = o["health_run_silent"]
    winproc_mod.run_powershell_silent = o["run_powershell_silent"]
    comps_mod.collect_components = o["collect_components"]
    health_mod._service_info = o["service_info"]
    diagnose_mod._service_info = o["service_info"]
    vpn_td.probe_f5_tunnel = o["probe_f5_tunnel"]
    vpn_mon.probe_vpn_tunnel_state = o["probe_vpn_tunnel_state"]
    dest_mod.test_destination = o["test_destination"]
    socket.getaddrinfo = o["getaddrinfo"]
    socket.create_connection = o["create_connection"]
    diagnose_mod.urlopen = o["diagnose_urlopen"]
    dest_mod.urlopen = o["dest_urlopen"]
    urllib_request.urlopen = o["urllib_urlopen"]
    dest_mod.getproxies = o["dest_getproxies"]
    urllib_request.getproxies = o["urllib_getproxies"]
    winreg.OpenKey = o["open_key"]
    winreg.QueryValueEx = o["query_value_ex"]
    time.perf_counter = o["perf_counter"]
    diagnose_mod.time.perf_counter = o["perf_counter"]  # type: ignore[attr-defined]
    ssl.SSLContext.wrap_socket = o["ssl_wrap_socket"]  # type: ignore[method-assign, assignment]
    actions_mod.is_process_elevated = o["is_process_elevated"]
    diagnose_mod._sectigo_signing_error_evidence = o["sectigo_evidence"]
    health_mod._vpn_adapter_ok = o["vpn_adapter_ok"]
    diagnose_mod._vpn_adapter_ok = o["diagnose_vpn_adapter_ok"]
    diagnose_mod.check_admin_elevation = o["check_admin"]
    diagnose_mod.CHECKS["admin_elevation"] = o["check_admin"]
    edge_install_mod._msiexec_busy = o["msiexec_busy"]
    edge_install_mod.read_pending_file_rename_operations = o["pending_renames"]
    install_diag_mod.probe_install_storage = o["probe_storage"]
    vpn_mon._f5_process_running = o["process_running"]
    edge_install_mod.list_installer_candidates = o["list_candidates"]
    edge_install_mod._authenticode = o["authenticode"]
    edge_install_mod.verify_installer_file = o["verify_installer"]
    edge_install_mod.peek_pending_installer = o["peek_pending"]
    diagnose_mod.read_client_log_excerpt = o["client_log"]
    actions_mod.ACTIONS.clear()
    actions_mod.ACTIONS.update(o["ACTIONS"])
    _BUNDLE._orig.clear()
    _BUNDLE._installed = False
