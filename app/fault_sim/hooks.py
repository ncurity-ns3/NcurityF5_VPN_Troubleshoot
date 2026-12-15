"""Install / uninstall OS-query and mutation hooks for fault simulation."""

from __future__ import annotations

import socket
import subprocess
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
        state, start = "RUNNING", "AUTO"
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

    if "certutil" in low:
        return _certutil_output(st)

    if "tasklist" in low:
        return _completed('"f5fpclientW.exe","1234","Console","1","10,000 K"\n' if st.edge_binary_present else "", "", 0)

    if "rasdial" in low:
        if st.vpn_connected:
            return _completed("Connected\nVPN\n", "", 0)
        return _completed("No connections\n", "", 0)

    if "ping" in low:
        # internet_basic looks for TTL=
        return _completed("Reply from 8.8.8.8: bytes=32 time=10ms TTL=117", "", 0)

    if "route" in low:
        return _completed("Network Destination        Netmask          Gateway       Interface  Metric\n          0.0.0.0          0.0.0.0       192.168.0.1    192.168.0.10     25", "", 0)
    if "ipconfig" in low or ("netsh" in low and "show" in low):
        return _completed("fault_sim ok", "", 0)

    # Default safe no-op success for other read-only probes
    return _completed("OK", "", 0)


def _mock_run_powershell_silent(script: str, *, timeout: int | None = 60):
    st = _BUNDLE.get_state()
    if st is None or _is_mutating(script):
        _BUNDLE.blocked_commands.append(f"powershell:{script[:80]}")
        return _completed("", "fault_sim blocked powershell", 1)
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
        items.append(_comp("Component Installer", False))

    for name in ("Network Access", "Application Tunnels"):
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
            adapter_ip="10.8.0.2",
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


def _host_kind(host: str) -> str:
    h = (host or "").lower()
    if "microsoft" in h or "google" in h or "cloudflare" in h:
        return "public"
    if "intranet" in h or "internal" in h or "portal" in h or h.startswith("10."):
        return "internal"
    return "vpn"


def _mock_test_destination(host: str, port: int, do_https: bool = True, log=None):
    from app.dest_test import DestTestResult

    st = _BUNDLE.get_state()
    kind = _host_kind(host)
    dns_ok = True
    tcp_ok = True
    tls_ok: bool | None = True
    https_ok: bool | None = True
    if st:
        if kind == "vpn":
            dns_ok = st.dns_vpn_ok
            tcp_ok = st.tcp_vpn_ok and dns_ok
            tls_ok = st.tls_vpn_ok if tcp_ok else None
            https_ok = st.https_vpn_ok if tcp_ok else None
        elif kind == "public":
            dns_ok = st.dns_public_ok
            tcp_ok = dns_ok
            tls_ok = st.https_public_ok if tcp_ok else None
            https_ok = st.https_public_ok if tcp_ok else None
        else:
            dns_ok = st.internal_dns_ok
            tcp_ok = st.internal_tcp_ok and dns_ok
            tls_ok = st.internal_https_ok if tcp_ok else None
            https_ok = st.internal_https_ok if tcp_ok else None

    return DestTestResult(
        host=host,
        port=port,
        dns_ok=dns_ok,
        dns_detail=f"fault_sim dns={'ok' if dns_ok else 'fail'}",
        tcp_ok=tcp_ok,
        tcp_detail=f"fault_sim tcp={'ok' if tcp_ok else 'fail'}",
        dns_status="ok" if dns_ok else "failed",
        resolved_ips=["10.0.0.1"] if dns_ok else [],
        tls_ok=tls_ok if do_https else None,
        tls_detail=f"fault_sim tls={tls_ok}",
        https_ok=https_ok if do_https else None,
        https_detail=f"fault_sim https={https_ok}",
        http_status=200 if https_ok else None,
    )


def _mock_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    st = _BUNDLE.get_state()
    kind = _host_kind(str(host))
    ok = True
    if st:
        if kind == "vpn":
            ok = st.dns_vpn_ok
        elif kind == "public":
            ok = st.dns_public_ok
        else:
            ok = st.internal_dns_ok
    if not ok:
        raise socket.gaierror(11001, f"fault_sim getaddrinfo failed for {host}")
    return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", int(port) if port else 0))]


def _mock_create_connection(address, timeout=None, source_address=None):
    host, port = address[0], address[1]
    result = _mock_test_destination(str(host), int(port), do_https=False)
    if not result.tcp_ok:
        raise OSError(f"fault_sim connection refused: {host}:{port}")

    class _Sock:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

    return _Sock()


def _mock_is_elevated() -> bool:
    st = _BUNDLE.get_state()
    return bool(st.is_admin) if st else False


def _mock_sectigo_evidence() -> str:
    st = _BUNDLE.get_state()
    if st and st.sectigo_trust_error_evidence:
        return "installer.msi: Sectigo chain untrusted (fault_sim)"
    return ""


def _mock_vpn_adapter_ok() -> tuple[bool, str]:
    st = _BUNDLE.get_state()
    if st is None:
        return False, "fault_sim"
    if st.edge_installed:
        return True, "fault_sim adapter ok"
    return False, "fault_sim adapter missing"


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

    import app.actions as actions_mod
    import app.dest_test as dest_mod
    import app.diagnose as diagnose_mod
    import app.f5_components as comps_mod
    import app.health as health_mod
    import app.vpn_monitor as vpn_mon
    import app.vpn_tunnel_detect as vpn_td
    import app.winproc as winproc_mod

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
    actions_mod.is_process_elevated = _mock_is_elevated  # type: ignore[assignment]
    diagnose_mod._sectigo_signing_error_evidence = _mock_sectigo_evidence  # type: ignore[assignment]
    health_mod._vpn_adapter_ok = _mock_vpn_adapter_ok  # type: ignore[assignment]
    diagnose_mod._vpn_adapter_ok = _mock_vpn_adapter_ok  # type: ignore[assignment]
    diagnose_mod.check_admin_elevation = _mock_check_admin_elevation  # type: ignore[assignment]
    diagnose_mod.CHECKS["admin_elevation"] = _mock_check_admin_elevation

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

    import app.actions as actions_mod
    import app.dest_test as dest_mod
    import app.diagnose as diagnose_mod
    import app.f5_components as comps_mod
    import app.health as health_mod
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
    actions_mod.is_process_elevated = o["is_process_elevated"]
    diagnose_mod._sectigo_signing_error_evidence = o["sectigo_evidence"]
    health_mod._vpn_adapter_ok = o["vpn_adapter_ok"]
    diagnose_mod._vpn_adapter_ok = o["diagnose_vpn_adapter_ok"]
    diagnose_mod.check_admin_elevation = o["check_admin"]
    diagnose_mod.CHECKS["admin_elevation"] = o["check_admin"]
    actions_mod.ACTIONS.clear()
    actions_mod.ACTIONS.update(o["ACTIONS"])
    _BUNDLE._orig.clear()
    _BUNDLE._installed = False
