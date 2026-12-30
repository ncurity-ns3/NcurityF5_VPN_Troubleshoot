"""F5 Edge Client component inventory (install status, path, version, service, evidence)."""

from __future__ import annotations

import ctypes
import json
import os
import winreg
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from app.health import _service_info, _uninstall_entries
from app.paths import troubleshoot_dir

LogFn = Callable[[str], None]

STATUS_INSTALLED = "설치됨"
STATUS_NOT_INSTALLED = "미설치"
STATUS_UNKNOWN = "확인 불가"
STATUS_INFO = "참고 정보"

_DOWNLOADED = Path(r"C:\Windows\Downloaded Program Files")
_PF_X86 = Path(r"C:\Program Files (x86)")
_PF_X64 = Path(r"C:\Program Files")
_SYSWOW64 = Path(r"C:\Windows\SysWOW64")
_SYSTEM32 = Path(r"C:\Windows\System32")


@dataclass
class ComponentInfo:
    name: str
    present: bool
    status: str = STATUS_NOT_INSTALLED
    version: str = ""
    path: str = ""
    service: str = ""
    service_status: str = ""
    reason: str = ""
    note: str = ""


def _file_version(path: Path) -> str:
    """Read Win32 FileVersion directly via version.dll (no PowerShell)."""
    if not path.is_file():
        return ""
    try:
        version_dll = ctypes.windll.version
        size = version_dll.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(str(path), 0, size, buf):
            return ""
        lptr = ctypes.c_void_p()
        llen = ctypes.c_uint()
        if version_dll.VerQueryValueW(buf, "\\", ctypes.byref(lptr), ctypes.byref(llen)):
            class _VSFixedFileInfo(ctypes.Structure):
                _fields_ = [
                    ("dwSignature", ctypes.c_uint32),
                    ("dwStrucVersion", ctypes.c_uint32),
                    ("dwFileVersionMS", ctypes.c_uint32),
                    ("dwFileVersionLS", ctypes.c_uint32),
                ]

            vs = ctypes.cast(lptr, ctypes.POINTER(_VSFixedFileInfo)).contents
            return (
                f"{vs.dwFileVersionMS >> 16}.{vs.dwFileVersionMS & 0xFFFF}."
                f"{vs.dwFileVersionLS >> 16}.{vs.dwFileVersionLS & 0xFFFF}"
            )
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _existing_files(candidates: list[Path]) -> list[Path]:
    return [p for p in candidates if p.is_file()]


def _first_version(files: list[Path]) -> str:
    for f in files:
        v = _file_version(f)
        if v:
            return v
    return ""


def _clsid_inproc_path(clsid: str) -> str:
    """Return InprocServer32/LocalServer32 path for a CLSID if registered."""
    for sub in (rf"CLSID\{clsid}", rf"WOW6432Node\CLSID\{clsid}"):
        for srv in ("InprocServer32", "LocalServer32"):
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{sub}\{srv}") as k:
                    val = str(winreg.QueryValueEx(k, "")[0]).strip().strip('"')
                    if val:
                        return val
            except OSError:
                continue
    return ""


def _hkcr_exists(subkey: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, subkey):
            return True
    except OSError:
        return False


def _service_image_path(service_name: str) -> str:
    """Read normalized ImagePath from HKLM\\SYSTEM\\CurrentControlSet\\Services\\<name>."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            rf"SYSTEM\CurrentControlSet\Services\{service_name}",
        ) as k:
            raw = str(winreg.QueryValueEx(k, "ImagePath")[0]).strip().strip('"')
    except OSError:
        return ""
    if not raw:
        return ""
    if raw.startswith(r"\??\\"):
        raw = raw[4:]
    elif raw.lower().startswith(r"\systemroot\\"):
        win_dir = os.environ.get("SystemRoot", r"C:\Windows")
        raw = win_dir + raw[len(r"\SystemRoot") :]
    return os.path.expandvars(raw)


def _format_service_state(service_name: str) -> tuple[bool, str, str]:
    """Return (installed, display_status, image_path)."""
    status, start = _service_info(service_name)
    if status == "MISSING":
        return False, STATUS_NOT_INSTALLED, ""
    if status == "ERROR":
        return False, STATUS_UNKNOWN, ""
    img = _service_image_path(service_name)
    state_label = f"설치됨 ({status} / 시작유형: {start or '?'})"
    return True, state_label, img


def _check_base_controls() -> ComponentInfo:
    files = _existing_files(
        [
            _DOWNLOADED / "urxhost.dll",
            _DOWNLOADED / "urSuperHost.dll",
            _DOWNLOADED / "vdeskctrl.dll",
        ]
    )
    clsid_path = _clsid_inproc_path("{E0FF21FA-B857-45C5-8621-F120A0C17FF2}")
    if files:
        reasons = [f"파일 확인({', '.join(f.name for f in files)})"]
        if clsid_path:
            reasons.append("COM 등록(F5 Networks Host Control)")
        return ComponentInfo(
            name="Base Controls",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="; ".join(reasons),
        )
    if clsid_path:
        return ComponentInfo(
            name="Base Controls",
            present=False,
            status=STATUS_UNKNOWN,
            path=clsid_path,
            reason="COM 등록만 존재하고 대상 DLL 파일 미확인",
        )
    return ComponentInfo(
        name="Base Controls",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="urxhost.dll/urSuperHost.dll/vdeskctrl.dll 및 COM 등록 미확인",
    )


def _check_network_access() -> ComponentInfo:
    files = _existing_files(
        [
            _DOWNLOADED / "f5vpn.exe",
            _DOWNLOADED / "urxdialer.dll",
        ]
    )
    drv_installed, drv_state, drv_img = _format_service_state("urvpndrv")
    if files:
        reasons = [f"파일 확인({', '.join(f.name for f in files)})"]
        if drv_installed:
            reasons.append("드라이버 urvpndrv 등록")
        return ComponentInfo(
            name="Network Access",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            service="urvpndrv",
            service_status=drv_state,
            reason="; ".join(reasons),
        )
    if drv_installed:
        return ComponentInfo(
            name="Network Access",
            present=False,
            status=STATUS_UNKNOWN,
            path=drv_img,
            service="urvpndrv",
            service_status=drv_state,
            reason="드라이버 urvpndrv는 있으나 f5vpn.exe 미확인",
        )
    return ComponentInfo(
        name="Network Access",
        present=False,
        status=STATUS_NOT_INSTALLED,
        service="urvpndrv",
        service_status=drv_state,
        reason="f5vpn.exe 및 urvpndrv 드라이버 미확인",
    )


def _check_application_tunnels() -> ComponentInfo:
    files = _existing_files(
        [
            _DOWNLOADED / "TunnelServer.exe",
            _DOWNLOADED / "TunnelServerX.dll",
        ]
    )
    clsid_path = _clsid_inproc_path("{41EF3CD2-D8CC-4438-84B1-280BB4E77C8E}")
    if files:
        reasons = [f"파일 확인({', '.join(f.name for f in files)})"]
        if clsid_path:
            reasons.append("COM 등록(Application Tunnel Control)")
        return ComponentInfo(
            name="Application Tunnels",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="; ".join(reasons),
        )
    if clsid_path:
        return ComponentInfo(
            name="Application Tunnels",
            present=False,
            status=STATUS_UNKNOWN,
            path=clsid_path,
            reason="COM 등록만 존재하고 TunnelServer 실행 파일 미확인",
        )
    return ComponentInfo(
        name="Application Tunnels",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="TunnelServer.exe/TunnelServerX.dll 미확인",
    )


def _check_endpoint_security() -> ComponentInfo:
    modern_files = _existing_files(
        [
            _DOWNLOADED / "f5InspectionHost.dll",
            _DOWNLOADED / "f5epi.exe",
            _DOWNLOADED / "f5certchk.dll",
            _DOWNLOADED / "Win32SystemCheck.dll",
            _DOWNLOADED / "cachecleaner.exe",
        ]
    )
    legacy_files: list[Path] = []
    for base in (_PF_X86 / "F5 Networks" / "Endpoint Inspector", _PF_X64 / "F5 Networks" / "Endpoint Inspector"):
        if base.is_dir():
            legacy_files.extend(p for p in base.glob("*.exe") if p.is_file())
            legacy_files.extend(p for p in base.glob("*.dll") if p.is_file())
    files = modern_files or legacy_files
    clsid_path = _clsid_inproc_path("{57C76689-F052-487B-A19F-855AFDDF28EE}")
    proto = _hkcr_exists("f5-epi")
    if files:
        reasons = [f"파일 확인({', '.join(f.name for f in files[:3])})"]
        if clsid_path:
            reasons.append("COM 등록(Policy Agent Host)")
        if proto:
            reasons.append("HKCR\\f5-epi 등록")
        return ComponentInfo(
            name="Endpoint Security",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="; ".join(reasons),
        )
    if clsid_path or proto:
        return ComponentInfo(
            name="Endpoint Security",
            present=False,
            status=STATUS_UNKNOWN,
            path=clsid_path,
            reason="COM/프로토콜 등록만 존재하고 실제 바이너리 파일 미확인",
        )
    return ComponentInfo(
        name="Endpoint Security",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="f5InspectionHost.dll/f5epi.exe 및 레거시 바이너리 미확인 (선택 구성 요소)",
    )


def _check_opswat() -> ComponentInfo:
    files = _existing_files(
        [
            _DOWNLOADED / "f5OesisInspectorCom4.dll",
            _DOWNLOADED / "libwaapi.dll",
            _DOWNLOADED / "wa_3rd_party_host_64.exe",
            _DOWNLOADED / "wa_3rd_party_host_32.exe",
        ]
    )
    clsid_path = _clsid_inproc_path("{A83FB16F-F96A-4724-A5B1-AC999860A218}")
    if files:
        reasons = [f"파일 확인({', '.join(f.name for f in files[:3])})"]
        if clsid_path:
            reasons.append("COM 등록(OesisInspectorCom4)")
        return ComponentInfo(
            name="OPSWAT Integration Libraries",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="; ".join(reasons),
        )
    if clsid_path:
        return ComponentInfo(
            name="OPSWAT Integration Libraries",
            present=False,
            status=STATUS_UNKNOWN,
            path=clsid_path,
            reason="COM 등록만 존재하고 OPSWAT DLL 미확인",
        )
    return ComponentInfo(
        name="OPSWAT Integration Libraries",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="f5OesisInspectorCom4.dll/libwaapi.dll 미확인 (선택 구성 요소)",
    )


def _check_component_installer() -> ComponentInfo:
    svc_name = "F5 Networks Component Installer"
    svc_installed, svc_state, svc_img = _format_service_state(svc_name)
    candidates = [
        _SYSWOW64 / "F5InstallerService.exe",
        _SYSTEM32 / "F5InstallerService.exe",
        _DOWNLOADED / "InstallerControl.dll",
        _DOWNLOADED / "f5instd.exe",
    ]
    if svc_img:
        candidates.insert(0, Path(svc_img))
    files = _existing_files(candidates)
    if svc_installed and files:
        return ComponentInfo(
            name="Component Installer",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            service=svc_name,
            service_status=svc_state,
            reason=f"서비스 등록 및 파일 확인({files[0].name})",
        )
    if svc_installed or files:
        return ComponentInfo(
            name="Component Installer",
            present=svc_installed,
            status=STATUS_INSTALLED if svc_installed else STATUS_UNKNOWN,
            version=_first_version(files),
            path=str(files[0]) if files else svc_img,
            service=svc_name,
            service_status=svc_state,
            reason="서비스 등록 확인" if svc_installed else "관련 파일만 존재하고 서비스 미등록",
        )
    return ComponentInfo(
        name="Component Installer",
        present=False,
        status=STATUS_NOT_INSTALLED,
        service=svc_name,
        service_status=svc_state,
        reason="서비스 및 F5InstallerService.exe/InstallerControl.dll 미확인",
    )


def _check_windows_logon_integration() -> ComponentInfo:
    svc_name = "F5PrelogonHelperService64"
    svc_installed, svc_state, svc_img = _format_service_state(svc_name)
    candidates = [
        _PF_X86 / "F5 VPN" / "F5CredProv64.dll",
        _PF_X86 / "F5 VPN" / "F5CredProv.dll",
        _PF_X86 / "F5 VPN" / "F5LogonUI.exe",
        _PF_X64 / "F5 VPN" / "F5CredProv64.dll",
        _SYSWOW64 / "F5PrelogonHelperService64.exe",
    ]
    if svc_img:
        candidates.insert(0, Path(svc_img))
    files = _existing_files(candidates)
    if svc_installed or files:
        reasons = []
        if svc_installed:
            reasons.append("서비스 F5PrelogonHelperService64 등록")
        if files:
            reasons.append(f"파일 확인({', '.join(f.name for f in files[:2])})")
        return ComponentInfo(
            name="Windows Logon Integration",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]) if files else svc_img,
            service=svc_name,
            service_status=svc_state,
            reason="; ".join(reasons),
        )
    return ComponentInfo(
        name="Windows Logon Integration",
        present=False,
        status=STATUS_NOT_INSTALLED,
        service=svc_name,
        service_status=svc_state,
        reason="F5PrelogonHelperService64 서비스 및 F5CredProv/F5LogonUI 파일 미확인 (선택 구성 요소)",
    )


def _check_edge_client(uninstall_entries: list[tuple[str, str]]) -> ComponentInfo:
    files = _existing_files(
        [
            _PF_X86 / "F5 VPN" / "f5fpclientW.exe",
            _PF_X64 / "F5 VPN" / "f5fpclientW.exe",
            _PF_X86 / "F5 Networks" / "Edge Client" / "f5fpclientW.exe",
            _PF_X64 / "F5 Networks" / "Edge Client" / "f5fpclientW.exe",
        ]
    )
    reg_hits = [(d, v) for d, v in uninstall_entries if "big-ip edge client" in d.lower() and "components" not in d.lower()]
    if files:
        reasons = [f"실행 파일 확인({files[0].name})"]
        if reg_hits:
            reasons.append(f"Uninstall 등록({reg_hits[0][0]})")
        return ComponentInfo(
            name="BIG-IP Edge Client",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files) or (reg_hits[0][1] if reg_hits else ""),
            path=str(files[0]),
            reason="; ".join(reasons),
        )
    if reg_hits:
        return ComponentInfo(
            name="BIG-IP Edge Client",
            present=False,
            status=STATUS_UNKNOWN,
            version=reg_hits[0][1],
            reason=f"Uninstall 등록({reg_hits[0][0]})만 존재하고 f5fpclientW.exe 미확인",
        )
    return ComponentInfo(
        name="BIG-IP Edge Client",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="f5fpclientW.exe 및 Uninstall 등록 미확인",
    )


def _check_edge_com_api() -> ComponentInfo:
    files = _existing_files(
        [
            _PF_X86 / "F5 VPN" / "f5fpapi.dll",
            _PF_X64 / "F5 VPN" / "f5fpapi.dll",
            _PF_X86 / "F5 Networks" / "Edge Client" / "f5fpapi.dll",
        ]
    )
    clsid_paths = [
        p
        for p in (
            _clsid_inproc_path("{52E776ED-C97A-4857-9A6F-ECE9014876F3}"),
            _clsid_inproc_path("{F4B28355-8DA2-404C-BD96-B528BB4FEC5F}"),
        )
        if p
    ]
    if files and clsid_paths:
        return ComponentInfo(
            name="BIG-IP Edge Client COM API",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="f5fpapi.dll 파일 및 COM CLSID 등록 확인",
        )
    if files:
        return ComponentInfo(
            name="BIG-IP Edge Client COM API",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]),
            reason="f5fpapi.dll 파일 확인 (COM CLSID 미확인)",
        )
    if clsid_paths:
        return ComponentInfo(
            name="BIG-IP Edge Client COM API",
            present=False,
            status=STATUS_UNKNOWN,
            path=clsid_paths[0],
            reason="COM CLSID 등록만 존재하고 f5fpapi.dll 미확인",
        )
    return ComponentInfo(
        name="BIG-IP Edge Client COM API",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="f5fpapi.dll 및 COM CLSID 미확인 (선택 구성 요소)",
    )


def _check_dns_relay_proxy() -> ComponentInfo:
    svc_name = "F5FltSrv"
    svc_installed, svc_state, svc_img = _format_service_state(svc_name)
    drv_installed, drv_state, drv_img = _format_service_state("F5FltDrv")
    candidates = [
        _SYSWOW64 / "F5FltSrv.exe",
        _SYSTEM32 / "F5FltSrv.exe",
        _SYSWOW64 / "drivers" / "F5FltDrv.sys",
        _SYSTEM32 / "drivers" / "F5FltDrv.sys",
    ]
    if svc_img:
        candidates.insert(0, Path(svc_img))
    if drv_img:
        candidates.append(Path(drv_img))
    files = _existing_files(candidates)
    combined_svc = f"F5FltSrv: {svc_state}" + (f" / 드라이버 F5FltDrv: {drv_state}" if drv_installed else "")
    if svc_installed or drv_installed:
        reasons = []
        if svc_installed:
            reasons.append("서비스 F5FltSrv 등록")
        if drv_installed:
            reasons.append("드라이버 F5FltDrv 등록")
        if files:
            reasons.append(f"파일 확인({files[0].name})")
        return ComponentInfo(
            name="DNS Relay Proxy",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]) if files else (svc_img or drv_img),
            service=svc_name,
            service_status=combined_svc,
            reason="; ".join(reasons),
        )
    if files:
        return ComponentInfo(
            name="DNS Relay Proxy",
            present=False,
            status=STATUS_UNKNOWN,
            version=_first_version(files),
            path=str(files[0]),
            service=svc_name,
            service_status=svc_state,
            reason="관련 파일은 존재하나 F5FltSrv/F5FltDrv 서비스 미등록",
        )
    return ComponentInfo(
        name="DNS Relay Proxy",
        present=False,
        status=STATUS_NOT_INSTALLED,
        service=svc_name,
        service_status=svc_state,
        reason="F5FltSrv 서비스, F5FltDrv 드라이버 및 실행 파일 미확인 (선택 구성 요소)",
    )


def _check_traffic_control() -> ComponentInfo:
    svc_name = "F5TrafficSrv"
    svc_installed, svc_state, svc_img = _format_service_state(svc_name)
    drv_installed, drv_state, drv_img = _format_service_state("f5ipfw")
    candidates = [
        _SYSWOW64 / "F5TrafficSrv.exe",
        _SYSTEM32 / "F5TrafficSrv.exe",
        _SYSTEM32 / "drivers" / "urfltv64.sys",
    ]
    if svc_img:
        candidates.insert(0, Path(svc_img))
    if drv_img:
        candidates.append(Path(drv_img))
    files = _existing_files(candidates)
    combined_svc = f"F5TrafficSrv: {svc_state}" + (f" / 드라이버 f5ipfw: {drv_state}" if drv_installed else "")
    if svc_installed or drv_installed:
        reasons = []
        if svc_installed:
            reasons.append("서비스 F5TrafficSrv 등록")
        if drv_installed:
            reasons.append("드라이버 f5ipfw 등록")
        if files:
            reasons.append(f"파일 확인({files[0].name})")
        return ComponentInfo(
            name="Traffic Control",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(files),
            path=str(files[0]) if files else (svc_img or drv_img),
            service=svc_name,
            service_status=combined_svc,
            reason="; ".join(reasons),
        )
    if files:
        return ComponentInfo(
            name="Traffic Control",
            present=False,
            status=STATUS_UNKNOWN,
            version=_first_version(files),
            path=str(files[0]),
            service=svc_name,
            service_status=svc_state,
            reason="관련 파일은 존재하나 F5TrafficSrv/f5ipfw 미등록",
        )
    return ComponentInfo(
        name="Traffic Control",
        present=False,
        status=STATUS_NOT_INSTALLED,
        service=svc_name,
        service_status=svc_state,
        reason="F5TrafficSrv 서비스 및 F5TrafficSrv.exe 미확인 (선택 구성 요소)",
    )


def _check_browser_helper() -> ComponentInfo:
    sso_files = _existing_files(
        [
            _PF_X86 / "F5 Networks" / "SSO" / "F5NetworksSSO.exe",
            _PF_X64 / "F5 Networks" / "SSO" / "F5NetworksSSO.exe",
        ]
    )
    if sso_files:
        return ComponentInfo(
            name="Browser Helper",
            present=True,
            status=STATUS_INSTALLED,
            version=_first_version(sso_files),
            path=str(sso_files[0]),
            reason=f"SSO/Browser Helper 실행 파일 확인({sso_files[0].name})",
        )
    mini = _existing_files([_DOWNLOADED / "f5_mini_browser.exe"])
    proto_vpn = _hkcr_exists("f5-vpn")
    if mini or proto_vpn:
        hints = []
        if mini:
            hints.append("f5_mini_browser.exe")
        if proto_vpn:
            hints.append("HKCR\\f5-vpn")
        return ComponentInfo(
            name="Browser Helper",
            present=False,
            status=STATUS_UNKNOWN,
            version=_first_version(mini),
            path=str(mini[0]) if mini else "",
            reason=f"전용 Browser Helper(F5NetworksSSO.exe) 미확인; {', '.join(hints)}만 확인되어 단독 설치 여부 확인 불가",
        )
    return ComponentInfo(
        name="Browser Helper",
        present=False,
        status=STATUS_NOT_INSTALLED,
        reason="F5NetworksSSO.exe 및 f5-vpn 프로토콜 미확인 (선택 구성 요소)",
    )


def collect_components(log: LogFn | None = None) -> list[ComponentInfo]:
    def _log(m: str) -> None:
        if log:
            log(m)

    items: list[ComponentInfo] = []
    _log("F5 구성 요소를 상세 수집합니다…")

    uninstall_entries = _uninstall_entries()
    checks = [
        _check_base_controls(),
        _check_network_access(),
        _check_application_tunnels(),
        _check_endpoint_security(),
        _check_opswat(),
        _check_component_installer(),
        _check_windows_logon_integration(),
        _check_edge_client(uninstall_entries),
        _check_edge_com_api(),
        _check_dns_relay_proxy(),
        _check_traffic_control(),
        _check_browser_helper(),
    ]

    for info in checks:
        info.note = info.status
        items.append(info)
        parts = [f"[{info.status}]"]
        if info.version:
            parts.append(f"v{info.version}")
        if info.path:
            parts.append(info.path)
        if info.service_status:
            parts.append(f"서비스({info.service_status})")
        _log(f"  {info.name}: {' | '.join(parts)}")
        if info.reason:
            _log(f"    근거: {info.reason}")

    for disp, ver in uninstall_entries:
        items.append(
            ComponentInfo(
                name=f"등록: {disp}",
                present=True,
                status=STATUS_INFO,
                version=ver,
                reason="Uninstall 레지스트리 등록",
                note="Uninstall 레지스트리",
            )
        )
        _log(f"  [참고] 등록 {disp}: {ver or '-'}")

    try:
        conflicts = list(_DOWNLOADED.glob("Conflict.*"))
        if conflicts:
            items.append(
                ComponentInfo(
                    name="삭제 잔존 (Conflict.*)",
                    present=False,
                    status=STATUS_INFO,
                    reason=f"Downloaded Program Files 내 Conflict.* {len(conflicts)}개 (참고 정보)",
                    note=f"{len(conflicts)}개",
                )
            )
            _log(f"  [참고] Conflict.* 잔존: {len(conflicts)}개")
    except OSError:
        pass

    return items


def write_component_report(items: list[ComponentInfo], log: LogFn | None = None) -> Path:
    base = troubleshoot_dir() / "03_F5"
    base.mkdir(parents=True, exist_ok=True)
    path = base / "component_versions.txt"
    lines = ["===== F5 구성 요소 상세 =====", ""]
    for it in items:
        lines.append(f"[{it.name}]")
        lines.append(f"  설치 상태: {it.status}")
        if it.version:
            lines.append(f"  파일 버전: {it.version}")
        if it.path:
            lines.append(f"  설치 경로: {it.path}")
        if it.service:
            lines.append(f"  관련 서비스: {it.service} -> {it.service_status}")
        if it.reason:
            lines.append(f"  판정 근거: {it.reason}")
        lines.append("")
    lines.append(
        "※ 선택 구성 요소 미설치 또는 구성 요소 간 버전 차이는 고객사 배포 패키지 구성에 따라 정상일 수 있으며, "
        "단독으로 설치 오류를 의미하지 않습니다."
    )
    from app.user_info import redact_json_value, write_masked_text

    write_masked_text(path, "\n".join(lines))

    json_path = base / "component_versions.json"
    json_path.write_text(
        json.dumps(redact_json_value([asdict(i) for i in items]), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if log:
        log(f"저장: {path}")
    return path
