"""F5 VPN tunnel detection via Windows RAS / IP Helper native APIs (STEP 5-13).

The installed "F5 Networks VPN Adapter" link state is NOT used as the tunnel
connected criterion. Active RAS/PPP sessions identified as F5 are.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Callable

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RAS_MaxEntryName = 256
RAS_MaxDeviceType = 16
RAS_MaxDeviceName = 128
RAS_MaxPhoneNumber = 128
RAS_MaxIpAddress = 15
MAX_PATH = 260

ERROR_SUCCESS = 0
ERROR_BUFFER_TOO_SMALL = 603

RASCS_Connected = 0x2000
RASP_PppIp = 0x8021

IF_TYPE_PPP = 23
IF_OPER_STATUS_UP = 1
GAA_FLAG_INCLUDE_PREFIX = 0x0010
GAA_FLAG_INCLUDE_ALL_INTERFACES = 0x0100
AF_UNSPEC = 0
AF_INET = 2
AF_INET6 = 23

_F5_DEVICE_MARKERS = (
    "f5 networks vpn adapter",
    "f5 networks",
    "f5 vpn",
    "big-ip edge",
    "bigip edge",
    "f5epg",
)
_THIRD_PARTY_MARKERS = (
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
    "softether",
)
_F5_PROCESS_NAMES = ("f5fpclientw.exe", "f5vpn.exe", "f5fpc.exe")

_PROBE_BUDGET_SEC = 3.0


# ---------------------------------------------------------------------------
# Public result
# ---------------------------------------------------------------------------


@dataclass
class RasSessionInfo:
    entry_name: str = ""
    device_name: str = ""
    device_type: str = ""
    ras_state: int = 0
    ras_state_label: str = ""
    ipv4: str = ""
    ipv6: str = ""
    entry_device_name: str = ""
    is_connected: bool = False
    status_query_ok: bool = True
    status_query_code: int = 0


@dataclass
class AdapterAddrInfo:
    name: str = ""
    description: str = ""
    if_index: int = 0
    if_type: int = 0
    oper_status: int = 0
    ipv4_addrs: list[str] = field(default_factory=list)
    ipv6_addrs: list[str] = field(default_factory=list)


@dataclass
class TunnelProbeResult:
    state: str = "unknown"  # connected | disconnected | unknown
    adapter_installed: bool | None = None
    tunnel_connected: bool | None = None
    adapter_ip: str = ""
    method: str = ""
    evidence: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    ras_entry_name: str = ""
    ras_device_name: str = ""
    ras_device_type: str = ""
    ras_state_label: str = ""
    if_name: str = ""
    if_index: int | None = None
    f5_reason: str = ""
    error: str = ""
    step_timings_ms: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# ctypes structures (Windows Unicode RAS)
# ---------------------------------------------------------------------------


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class RASCONN(ctypes.Structure):
    # Windows RAS headers use 4-byte packing; default 8-byte packing yields ERROR_INVALID_SIZE (632).
    _pack_ = 4
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("hrasconn", wintypes.HANDLE),
        ("szEntryName", wintypes.WCHAR * (RAS_MaxEntryName + 1)),
        ("szDeviceType", wintypes.WCHAR * (RAS_MaxDeviceType + 1)),
        ("szDeviceName", wintypes.WCHAR * (RAS_MaxDeviceName + 1)),
        ("szPhonebook", wintypes.WCHAR * MAX_PATH),
        ("dwSubEntry", wintypes.DWORD),
        ("guidEntry", GUID),
        ("dwFlags", wintypes.DWORD),
        ("luid", LUID),
        ("guidCorrelationId", GUID),
    ]


class RASCONNSTATUS(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("rasconnstate", wintypes.DWORD),
        ("dwError", wintypes.DWORD),
        ("szDeviceType", wintypes.WCHAR * (RAS_MaxDeviceType + 1)),
        ("szDeviceName", wintypes.WCHAR * (RAS_MaxDeviceName + 1)),
        ("szPhoneNumber", wintypes.WCHAR * (RAS_MaxPhoneNumber + 1)),
    ]


class RASPPPIP(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("dwError", wintypes.DWORD),
        ("szIpAddress", wintypes.WCHAR * (RAS_MaxIpAddress + 1)),
        ("szServerIpAddress", wintypes.WCHAR * (RAS_MaxIpAddress + 1)),
        ("dwOptions", wintypes.DWORD),
        ("dwServerOptions", wintypes.DWORD),
    ]


class SOCKADDR(ctypes.Structure):
    _fields_ = [("sa_family", wintypes.USHORT), ("sa_data", ctypes.c_char * 14)]


class SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.POINTER(SOCKADDR)), ("iSockaddrLength", ctypes.c_int)]


class IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
    pass


IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
    ("Length", wintypes.ULONG),
    ("Flags", wintypes.DWORD),
    ("Next", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
    ("Address", SOCKET_ADDRESS),
    ("PrefixOrigin", ctypes.c_int),
    ("SuffixOrigin", ctypes.c_int),
    ("DadState", ctypes.c_int),
    ("ValidLifetime", wintypes.ULONG),
    ("PreferredLifetime", wintypes.ULONG),
    ("LeaseLifetime", wintypes.ULONG),
    ("OnLinkPrefixLength", ctypes.c_ubyte),
]


class IP_ADAPTER_ADDRESSES(ctypes.Structure):
    pass


IP_ADAPTER_ADDRESSES._fields_ = [
    ("Length", wintypes.ULONG),
    ("IfIndex", wintypes.DWORD),
    ("Next", ctypes.POINTER(IP_ADAPTER_ADDRESSES)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", wintypes.LPWSTR),
    ("Description", wintypes.LPWSTR),
    ("FriendlyName", wintypes.LPWSTR),
    ("PhysicalAddress", wintypes.BYTE * 8),
    ("PhysicalAddressLength", wintypes.DWORD),
    ("Flags", wintypes.DWORD),
    ("Mtu", wintypes.DWORD),
    ("IfType", wintypes.DWORD),
    ("OperStatus", ctypes.c_int),
    # remaining fields unused
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _blob_has(markers: tuple[str, ...], *parts: str) -> bool:
    blob = " ".join(p or "" for p in parts).lower()
    return any(m in blob for m in markers)


def _is_f5_device_text(*parts: str) -> bool:
    return _blob_has(_F5_DEVICE_MARKERS, *parts)


def _is_third_party_text(*parts: str) -> bool:
    if _is_f5_device_text(*parts):
        return False
    return _blob_has(_THIRD_PARTY_MARKERS, *parts)


def _ras_state_label(state: int) -> str:
    if state == RASCS_Connected:
        return "Connected"
    return f"0x{state:X}"


def _host_token(host: str) -> str:
    h = (host or "").strip().lower()
    for p in ("https://", "http://"):
        if h.startswith(p):
            h = h[len(p) :]
    return h.split("/")[0].split(":")[0].strip()


# ---------------------------------------------------------------------------
# Native RAS / IP Helper
# ---------------------------------------------------------------------------


def _load_ras() -> ctypes.WinDLL | None:
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("rasapi32", use_last_error=True)
    except OSError:
        return None


def _enum_ras_connections_native() -> tuple[list[RasSessionInfo] | None, str]:
    """Return (sessions, error). sessions=None means API failure."""
    ras = _load_ras()
    if ras is None:
        return None, "rasapi32 unavailable"

    RasEnumConnectionsW = ras.RasEnumConnectionsW
    RasEnumConnectionsW.argtypes = [
        ctypes.POINTER(RASCONN),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    RasEnumConnectionsW.restype = wintypes.DWORD

    RasGetConnectStatusW = ras.RasGetConnectStatusW
    RasGetConnectStatusW.argtypes = [wintypes.HANDLE, ctypes.POINTER(RASCONNSTATUS)]
    RasGetConnectStatusW.restype = wintypes.DWORD

    RasGetProjectionInfoW = ras.RasGetProjectionInfoW
    RasGetProjectionInfoW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    ]
    RasGetProjectionInfoW.restype = wintypes.DWORD

    RasGetEntryPropertiesW = ras.RasGetEntryPropertiesW
    RasGetEntryPropertiesW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    ]
    RasGetEntryPropertiesW.restype = wintypes.DWORD

    buf_bytes = wintypes.DWORD(ctypes.sizeof(RASCONN))
    count = wintypes.DWORD(0)
    # Probe required size
    rc = RasEnumConnectionsW(None, ctypes.byref(buf_bytes), ctypes.byref(count))
    if rc not in (ERROR_SUCCESS, ERROR_BUFFER_TOO_SMALL):
        # Some builds want a one-slot buffer first
        one = RASCONN()
        one.dwSize = ctypes.sizeof(RASCONN)
        buf_bytes = wintypes.DWORD(ctypes.sizeof(RASCONN))
        count = wintypes.DWORD(0)
        rc = RasEnumConnectionsW(ctypes.byref(one), ctypes.byref(buf_bytes), ctypes.byref(count))
        if rc == ERROR_BUFFER_TOO_SMALL:
            pass
        elif rc != ERROR_SUCCESS:
            return None, f"RasEnumConnectionsW rc={rc}"
        else:
            count_val = int(count.value)
            if count_val == 0:
                return [], ""
            # fall through with sized buffer
    if int(count.value) == 0 and rc == ERROR_SUCCESS:
        return [], ""

    nslot = max(int(buf_bytes.value // ctypes.sizeof(RASCONN)), int(count.value) or 1, 1)
    Arr = RASCONN * nslot
    arr = Arr()
    for i in range(nslot):
        arr[i].dwSize = ctypes.sizeof(RASCONN)
    buf_bytes = wintypes.DWORD(ctypes.sizeof(arr))
    count = wintypes.DWORD(0)
    rc = RasEnumConnectionsW(arr, ctypes.byref(buf_bytes), ctypes.byref(count))
    if rc == ERROR_BUFFER_TOO_SMALL:
        nslot = max(int(buf_bytes.value // ctypes.sizeof(RASCONN)), 1)
        Arr = RASCONN * nslot
        arr = Arr()
        for i in range(nslot):
            arr[i].dwSize = ctypes.sizeof(RASCONN)
        buf_bytes = wintypes.DWORD(ctypes.sizeof(arr))
        count = wintypes.DWORD(0)
        rc = RasEnumConnectionsW(arr, ctypes.byref(buf_bytes), ctypes.byref(count))
    if rc != ERROR_SUCCESS:
        return None, f"RasEnumConnectionsW rc={rc}"

    sessions: list[RasSessionInfo] = []
    for i in range(int(count.value)):
        c = arr[i]
        entry = c.szEntryName or ""
        device_name = c.szDeviceName or ""
        device_type = c.szDeviceType or ""
        st = RASCONNSTATUS()
        st.dwSize = ctypes.sizeof(RASCONNSTATUS)
        src = RasGetConnectStatusW(c.hrasconn, ctypes.byref(st))
        state = int(st.rasconnstate) if src == ERROR_SUCCESS else 0
        if src == ERROR_SUCCESS:
            if st.szDeviceName:
                device_name = st.szDeviceName
            if st.szDeviceType:
                device_type = st.szDeviceType
        ipv4 = ""
        ipv6 = ""
        ppp = RASPPPIP()
        ppp.dwSize = ctypes.sizeof(RASPPPIP)
        pcb = wintypes.DWORD(ctypes.sizeof(RASPPPIP))
        pr = RasGetProjectionInfoW(c.hrasconn, RASP_PppIp, ctypes.byref(ppp), ctypes.byref(pcb))
        if pr == ERROR_SUCCESS and ppp.dwError == 0:
            ipv4 = (ppp.szIpAddress or "").strip()

        # Skip RasGetEntryPropertiesW buffer parsing: oversized/malformed phonebook
        # entries have caused intermittent native process exits during diagnosis.
        # RASCONNSTATUS device fields are sufficient for F5 attribution.
        entry_device = ""

        sessions.append(
            RasSessionInfo(
                entry_name=entry,
                device_name=device_name,
                device_type=device_type,
                ras_state=state,
                ras_state_label=_ras_state_label(state),
                ipv4=ipv4,
                ipv6=ipv6,
                entry_device_name=entry_device,
                is_connected=(src == ERROR_SUCCESS and state == RASCS_Connected),
                status_query_ok=(src == ERROR_SUCCESS),
                status_query_code=int(src),
            )
        )
    return sessions, ""


def _ras_entry_device_name(RasGetEntryPropertiesW, entry_name: str) -> str:
    """Best-effort read of phonebook entry device name (szDeviceName offset)."""
    if not entry_name:
        return ""
    try:
        # RASENTRY is versioned; allocate large buffer and read WCHAR device fields
        # after known header. We only need szDeviceName which sits after szLocalPhoneNumber
        # in classic layout — use documented dwSize growth instead.
        size = wintypes.DWORD(0)
        rc = RasGetEntryPropertiesW(None, entry_name, None, ctypes.byref(size), None, None)
        if size.value < 64:
            size = wintypes.DWORD(4096)
        buf = (ctypes.c_ubyte * int(size.value))()
        # First DWORD is dwSize
        ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = size.value
        rc = RasGetEntryPropertiesW(
            None, entry_name, ctypes.byref(buf), ctypes.byref(size), None, None
        )
        if rc != ERROR_SUCCESS:
            return ""
        # Layout (Unicode RASENTRY): dwSize(4)+pad + many fields…
        # szDeviceName is at a stable late offset on modern Windows when using
        # RasGetEntryProperties — parse via memory scan for F5 marker as fallback.
        raw = ctypes.wstring_at(ctypes.addressof(buf), max(0, size.value // 2))
        # Extract readable segments
        parts = [p.strip() for p in raw.split("\x00") if p.strip()]
        for p in parts:
            if _is_f5_device_text(p):
                return p
            low = p.lower()
            if "vpn adapter" in low or "wan miniport" in low:
                return p
        return ""
    except Exception:  # noqa: BLE001
        return ""


def _enum_adapters_native() -> tuple[list[AdapterAddrInfo] | None, str]:
    if sys.platform != "win32":
        return None, "not windows"
    try:
        iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    except OSError as e:
        return None, str(e)

    GetAdaptersAddresses = iphlpapi.GetAdaptersAddresses
    GetAdaptersAddresses.argtypes = [
        wintypes.ULONG,
        wintypes.ULONG,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.ULONG),
    ]
    GetAdaptersAddresses.restype = wintypes.ULONG

    flags = GAA_FLAG_INCLUDE_PREFIX | GAA_FLAG_INCLUDE_ALL_INTERFACES
    size = wintypes.ULONG(15000)
    buf = ctypes.create_string_buffer(size.value)
    rc = GetAdaptersAddresses(AF_UNSPEC, flags, None, buf, ctypes.byref(size))
    if rc == 111:  # ERROR_BUFFER_OVERFLOW
        buf = ctypes.create_string_buffer(size.value)
        rc = GetAdaptersAddresses(AF_UNSPEC, flags, None, buf, ctypes.byref(size))
    if rc != 0:
        return None, f"GetAdaptersAddresses rc={rc}"

    out: list[AdapterAddrInfo] = []
    try:
        ptr = ctypes.cast(buf, ctypes.POINTER(IP_ADAPTER_ADDRESSES))
        while ptr:
            a = ptr.contents
            info = AdapterAddrInfo(
                name=(a.FriendlyName or ""),
                description=(a.Description or ""),
                if_index=int(a.IfIndex),
                if_type=int(a.IfType),
                oper_status=int(a.OperStatus),
            )
            u = a.FirstUnicastAddress
            while u:
                ua = u.contents
                sa = ua.Address.lpSockaddr
                if sa:
                    fam = int(sa.contents.sa_family)
                    raw_sa = ctypes.string_at(sa, max(ua.Address.iSockaddrLength, 16))
                    if fam == AF_INET and len(raw_sa) >= 8:
                        ip = ".".join(str(b) for b in raw_sa[4:8])
                        if not ip.startswith("169.254."):
                            info.ipv4_addrs.append(ip)
                    elif fam == AF_INET6 and len(raw_sa) >= 24:
                        # sockaddr_in6: family(2)+port(2)+flow(4)+addr(16)
                        addr = raw_sa[8:24]
                        if not (addr[0] == 0xFE and (addr[1] & 0xC0) == 0x80):
                            hextets = [
                                f"{(addr[i] << 8 | addr[i + 1]):x}" for i in range(0, 16, 2)
                            ]
                            info.ipv6_addrs.append(":".join(hextets))
                u = ua.Next
            out.append(info)
            ptr = a.Next
    except Exception as e:  # noqa: BLE001
        return None, f"GetAdaptersAddresses_parse {e}"
    return out, ""


def _f5_process_running_native() -> bool | None:
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * MAX_PATH),
            ]

        CreateToolhelp32Snapshot = kernel32.CreateToolhelp32Snapshot
        Process32FirstW = kernel32.Process32FirstW
        Process32NextW = kernel32.Process32NextW
        CloseHandle = kernel32.CloseHandle

        snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value:
            return None
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if not Process32FirstW(snap, ctypes.byref(pe)):
                return False
            while True:
                name = (pe.szExeFile or "").lower()
                if name in _F5_PROCESS_NAMES:
                    return True
                if not Process32NextW(snap, ctypes.byref(pe)):
                    break
            return False
        finally:
            CloseHandle(snap)
    except Exception:  # noqa: BLE001
        return None


def _match_adapter_for_ip(
    adapters: list[AdapterAddrInfo], ipv4: str, ipv6: str = ""
) -> AdapterAddrInfo | None:
    for a in adapters:
        if ipv4 and ipv4 in a.ipv4_addrs:
            return a
        if ipv6 and ipv6 in a.ipv6_addrs:
            return a
    return None


def _attribute_f5(
    sess: RasSessionInfo,
    *,
    adapter_installed: bool | None,
    process_ok: bool | None,
    user_host: str,
    adapters: list[AdapterAddrInfo],
) -> tuple[str, str]:
    """Return (verdict, reason) where verdict is f5 | other | ambiguous."""
    if _is_third_party_text(sess.entry_name, sess.device_name, sess.entry_device_name):
        return "other", "third_party_device_or_entry"
    if _is_f5_device_text(sess.device_name, sess.entry_device_name, sess.device_type):
        matched = sess.entry_device_name or sess.device_name or sess.device_type
        return "f5", f"ras_device_marker matched={matched!r}"

    host = _host_token(user_host)
    entry_l = (sess.entry_name or "").lower()
    host_in_entry = bool(host and host in entry_l)

    # Medium confidence: F5 adapter present + connected RAS with PPP IP + not third-party.
    # Do not require F5 adapter OperStatus=Up (it is often Disconnected while PPP is up).
    ppp_like = (
        "ppp" in (sess.device_type or "").lower()
        or "vpn" in (sess.device_type or "").lower()
        or "wan miniport" in (sess.device_name or "").lower()
        or "ppp" in (sess.device_name or "").lower()
        or bool(sess.ipv4 or sess.ipv6)
    )
    if adapter_installed is True and sess.is_connected and ppp_like and (sess.ipv4 or sess.ipv6):
        adp = _match_adapter_for_ip(adapters, sess.ipv4, sess.ipv6)
        if adp and _is_third_party_text(adp.name, adp.description):
            return "other", "matched_iface_third_party"
        if host_in_entry:
            return "f5", "f5_adapter_installed+ras_ppp_ip+user_host_in_entry"
        # Without host match: still F5 when Edge-style PPP and no competing VPN adapters up
        other_up = [
            a
            for a in adapters
            if a.oper_status == IF_OPER_STATUS_UP
            and _is_third_party_text(a.name, a.description)
        ]
        if not other_up and process_ok is not False:
            return "f5", "f5_adapter_installed+ras_ppp_ip+no_third_party_up"
        return "ambiguous", "ras_ppp_without_f5_device_marker"

    if host_in_entry and sess.is_connected and adapter_installed is True:
        return "ambiguous", "host_in_entry_but_incomplete_ppp_evidence"
    return "ambiguous", "insufficient_f5_attribution"


def classify_sessions(
    sessions: list[RasSessionInfo],
    *,
    adapter_installed: bool | None,
    process_ok: bool | None,
    user_host: str,
    adapters: list[AdapterAddrInfo],
    ras_error: str = "",
) -> TunnelProbeResult:
    """Pure classification used by native probe and unit tests/fixtures."""
    result = TunnelProbeResult(adapter_installed=adapter_installed, method="classify")
    if ras_error:
        result.state = "unknown"
        result.tunnel_connected = None
        result.error = ras_error
        result.evidence.append(f"RAS_ERROR {ras_error}")
        result.f5_reason = "ras_api_failed"
        return result

    result.evidence.append(f"ras_sessions={len(sessions)}")
    result.evidence.append(f"adapter_installed={adapter_installed}")
    result.evidence.append(f"f5_process={process_ok}")
    if user_host:
        result.evidence.append(f"user_vpn_host={user_host}")

    f5_connected: list[tuple[RasSessionInfo, str]] = []
    other_connected = 0
    ambiguous = 0
    status_unconfirmed = 0
    for s in sessions:
        result.evidence.append(
            f"RAS entry={s.entry_name!r} state={s.ras_state_label} "
            f"dev={s.device_name!r}/{s.device_type!r} entry_dev={s.entry_device_name!r} "
            f"ip={s.ipv4 or s.ipv6 or '-'} status_query_ok={s.status_query_ok} "
            f"status_query_code={s.status_query_code}"
        )
        if not s.status_query_ok:
            status_unconfirmed += 1
            continue
        if not s.is_connected:
            # A listed session that is still connecting or disconnecting is not
            # confirmed as disconnected. RASCS_Disconnected is 8193.
            if s.ras_state != 8193 and "disconnected" not in (s.ras_state_label or "").lower():
                status_unconfirmed += 1
            continue
        verdict, reason = _attribute_f5(
            s,
            adapter_installed=adapter_installed,
            process_ok=process_ok,
            user_host=user_host,
            adapters=adapters,
        )
        result.evidence.append(f"attribute entry={s.entry_name!r} => {verdict} ({reason})")
        if verdict == "f5":
            f5_connected.append((s, reason))
        elif verdict == "other":
            other_connected += 1
        else:
            ambiguous += 1

    if f5_connected:
        # Prefer session whose entry contains user host when multiple
        host = _host_token(user_host)
        chosen = f5_connected[0]
        if host:
            for pair in f5_connected:
                if host in (pair[0].entry_name or "").lower():
                    chosen = pair
                    break
        sess, reason = chosen
        adp = _match_adapter_for_ip(adapters, sess.ipv4, sess.ipv6)
        result.state = "connected"
        result.tunnel_connected = True
        result.adapter_ip = sess.ipv4 or sess.ipv6 or ""
        result.ras_entry_name = sess.entry_name
        result.ras_device_name = sess.device_name or sess.entry_device_name
        result.ras_device_type = sess.device_type
        result.ras_state_label = sess.ras_state_label
        result.f5_reason = reason
        if adp:
            result.if_name = adp.name
            result.if_index = adp.if_index
            result.evidence.append(
                f"iface name={adp.name!r} ifIndex={adp.if_index} ifType={adp.if_type} "
                f"oper={adp.oper_status}"
            )
        result.evidence.append(f"판정=connected reason={reason}")
        return result

    if status_unconfirmed and not f5_connected:
        result.state = "unknown"
        result.tunnel_connected = None
        result.f5_reason = "ras_session_status_unconfirmed"
        result.evidence.append(
            f"판정=unknown (상태를 확인하지 못한 RAS 세션 {status_unconfirmed}개)"
        )
        return result

    if ambiguous and not f5_connected:
        result.state = "unknown"
        result.tunnel_connected = None
        result.f5_reason = "ambiguous_ras_sessions"
        result.evidence.append("판정=unknown (F5 귀속 불명 RAS 세션 존재)")
        return result

    # Successful enum, no F5 connected session
    if other_connected and not f5_connected:
        result.evidence.append(f"third_party_connected={other_connected} (F5 아님)")
    result.state = "disconnected"
    result.tunnel_connected = False
    result.f5_reason = "no_f5_ras_connected"
    result.evidence.append("판정=disconnected (F5 RAS 연결 없음)")
    # Process alone must not flip to connected
    if process_ok is True:
        result.evidence.append("f5_process_running_ignored_for_connected")
    return result


def probe_f5_tunnel(
    *,
    user_host: str = "",
    adapter_installed: bool | None = None,
    budget_sec: float = _PROBE_BUDGET_SEC,
    # Test injection
    _sessions: list[RasSessionInfo] | None = None,
    _adapters: list[AdapterAddrInfo] | None = None,
    _process_ok: bool | None = None,
    _ras_error: str | None = None,
) -> TunnelProbeResult:
    """Probe F5 VPN tunnel state. Native APIs first; no netsh/ipconfig/PowerShell hot path."""
    t0 = time.perf_counter()
    steps: dict[str, float] = {}
    deadline = t0 + max(0.5, budget_sec)

    def _left() -> float:
        return max(0.05, deadline - time.perf_counter())

    # Adapter install (registry) — cheap, separate from tunnel link
    t_a = time.perf_counter()
    if adapter_installed is None:
        try:
            from app.health import _vpn_adapter_ok

            ok, status = _vpn_adapter_ok()
            if status.startswith("확인 실패"):
                adapter_installed = None
            else:
                adapter_installed = bool(ok)
        except Exception as e:  # noqa: BLE001
            adapter_installed = None
            steps["adapter_install_err"] = 1.0
    steps["adapter_install_ms"] = (time.perf_counter() - t_a) * 1000

    t_p = time.perf_counter()
    if _process_ok is not None:
        process_ok = _process_ok
    else:
        process_ok = _f5_process_running_native()
    steps["process_ms"] = (time.perf_counter() - t_p) * 1000

    if not user_host:
        try:
            from app.resolve import resolve_vpn_fqdn

            user_host, _src = resolve_vpn_fqdn()
        except Exception:  # noqa: BLE001
            user_host = ""

    ras_error = ""
    t_r = time.perf_counter()
    if _sessions is not None or _ras_error is not None:
        sessions = list(_sessions or [])
        ras_error = _ras_error or ""
        method = "fixture"
    else:
        if _left() < 0.1:
            result = TunnelProbeResult(
                state="unknown",
                adapter_installed=adapter_installed,
                tunnel_connected=None,
                method="timeout",
                error="budget_exhausted_before_ras",
                f5_reason="timeout",
                evidence=["budget exhausted before RAS"],
            )
            result.elapsed_ms = (time.perf_counter() - t0) * 1000
            result.step_timings_ms = steps
            return result
        sessions_or_none, ras_error = _enum_ras_connections_native()
        if sessions_or_none is None:
            sessions = []
            method = "ras_failed"
            ras_error = ras_error or "ras_enum_failed"
        else:
            sessions = sessions_or_none
            method = "ras_native"
            ras_error = ""
    steps["ras_ms"] = (time.perf_counter() - t_r) * 1000

    t_i = time.perf_counter()
    if _adapters is not None:
        adapters = list(_adapters)
    else:
        adapters_or_none, aerr = _enum_adapters_native()
        adapters = adapters_or_none or []
        if aerr:
            steps["adapters_err"] = 1.0
            adapters = []
    steps["adapters_ms"] = (time.perf_counter() - t_i) * 1000

    result = classify_sessions(
        sessions,
        adapter_installed=adapter_installed,
        process_ok=process_ok,
        user_host=user_host,
        adapters=adapters,
        ras_error=ras_error,
    )
    if method == "ras_failed" and _sessions is None and _left() > 0.3:
        t_f = time.perf_counter()
        fallback = _fallback_rasdial_hint()
        steps["rasdial_ms"] = (time.perf_counter() - t_f) * 1000
        if fallback:
            result.evidence.extend(fallback)
            result.evidence.append("판정=unknown 유지 (RAS API 실패, rasdial은 참고만)")

    result.method = method
    result.adapter_installed = adapter_installed
    result.step_timings_ms = steps
    result.elapsed_ms = (time.perf_counter() - t0) * 1000
    result.evidence.append(f"method={method}")
    result.evidence.append(f"elapsed_ms={result.elapsed_ms:.1f}")
    for k, v in steps.items():
        result.evidence.append(f"timing_{k}={v:.1f}")
    return result


def _fallback_rasdial_hint() -> list[str]:
    """Lightweight auxiliary read — never alone marks connected."""
    try:
        from app.winproc import run_silent

        r = run_silent(["rasdial"], timeout=2)
        text = ""
        if r.stdout:
            for enc in ("cp949", "utf-8"):
                try:
                    text = r.stdout.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                text = r.stdout.decode("utf-8", errors="replace")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return [f"rasdial_line={ln}" for ln in lines[:12]]
    except Exception as e:  # noqa: BLE001
        return [f"rasdial_error={e}"]
