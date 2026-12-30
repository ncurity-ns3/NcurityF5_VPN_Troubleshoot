"""Edge Client install health — Healthy / Warning / Unhealthy / NotChecked."""

from __future__ import annotations

import threading
import winreg
from dataclasses import dataclass, field
from pathlib import Path

from app.paths import resource_path
from app.winproc import run_silent

F5_VPN_DIR = Path(r"C:\Program Files (x86)\F5 VPN")
F5_VPN_CLIENT = F5_VPN_DIR / "f5fpclientW.exe"
LEGACY_EDGE_DIR = Path(r"C:\Program Files (x86)\F5 Networks\Edge Client")
DOWNLOADED = Path(r"C:\Windows\Downloaded Program Files")
COMPONENT_EXES = [
    DOWNLOADED / "f5vpn.exe",
    DOWNLOADED / "TunnelServer.exe",
]

F5_SERVICES = [
    "F5 Networks Component Installer",
    "F5FltSrv",
    "F5TrafficSrv",
    "F5PrelogonHelperService64",
]
OS_VPN_SERVICES = ["RasMan", "TapiSrv", "SstpSvc"]
VPN_ADAPTER_NAME = "F5 Networks VPN Adapter"

# status: ok | warn | fail | unknown | info
StatusLevel = str  # Healthy | Warning | Unhealthy | Unknown | NotChecked

REQUIRED_F5_COMPONENTS = (
    "Network Access",
    "Application Tunnels",
    "Component Installer",
)
OPTIONAL_F5_COMPONENTS = (
    "Base Controls",
    "Endpoint Security",
    "OPSWAT Integration Libraries",
    "Windows Logon Integration",
    "BIG-IP Edge Client COM API",
    "DNS Relay Proxy",
    "Traffic Control",
    "Browser Helper",
)
OPTIONAL_SERVICE_COMPONENTS = (
    ("DNS Relay Proxy", "F5FltSrv"),
    ("Traffic Control", "F5TrafficSrv"),
    ("Windows Logon Integration", "F5PrelogonHelperService64"),
)


@dataclass
class HealthItem:
    label: str
    status: str  # ok | warn | fail | unknown | info
    detail: str = ""
    evidence: list[str] = field(default_factory=list)


@dataclass
class HealthCheck:
    status: StatusLevel  # Healthy | Warning | Unhealthy | Unknown | NotChecked
    summary: str
    reasons: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    items: list[HealthItem] = field(default_factory=list)

    @property
    def healthy(self) -> bool:
        """Backward-compatible: True only for pure Healthy."""
        return self.status == "Healthy"


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _service_info(name: str) -> tuple[str, str]:
    """Query Windows service runtime state and start type via sc.

    Never treats query failure as MANUAL/normal. Returns (status, start_type):
    - status: RUNNING | STOPPED | STOP_PENDING | START_PENDING | PAUSED | MISSING | UNKNOWN | ERROR
    - start_type: AUTO | MANUAL | DISABLED | UNKNOWN | "" (only when MISSING)
    """
    try:
        r = run_silent(["sc", "query", name], timeout=8)
        text = _decode(r.stdout) + "\n" + _decode(r.stderr)
        if r.returncode == 1060 or (r.returncode != 0 and "1060" in text):
            return "MISSING", ""
        if r.returncode != 0:
            return "ERROR", "UNKNOWN"
        status = "UNKNOWN"
        for tok in ("STOP_PENDING", "START_PENDING", "RUNNING", "STOPPED", "PAUSED"):
            if tok in text:
                status = tok
                break
        r2 = run_silent(["sc", "qc", name], timeout=8)
        if r2.returncode != 0:
            return status, "UNKNOWN"
        qc = _decode(r2.stdout)
        if "AUTO_START" in qc:
            start = "AUTO"
        elif "DEMAND_START" in qc:
            start = "MANUAL"
        elif "DISABLED" in qc:
            start = "DISABLED"
        else:
            start = "UNKNOWN"
        return status, start
    except Exception:  # noqa: BLE001
        return "ERROR", "UNKNOWN"


def classify_os_vpn_service(status: str, start: str) -> str:
    """Shared OS VPN service verdict used by both Home health check and Issue diagnosis.

    Returns one of:
    - 'missing'      : service does not exist
    - 'disabled'     : service start type is DISABLED
    - 'stopped_auto' : AUTO-start service is not RUNNING
    - 'pending'      : service is in STOP_PENDING / START_PENDING / PAUSED transition
    - 'unknown'      : query error, UNKNOWN status, or UNKNOWN/empty start type
    - 'idle_manual'  : confirmed STOPPED + MANUAL (normal idle when VPN disconnected)
    - 'running'      : confirmed RUNNING with known start type
    """
    if status == "MISSING":
        return "missing"
    if status in ("ERROR", "UNKNOWN") or start in ("", "UNKNOWN"):
        return "unknown"
    if start == "DISABLED":
        return "disabled"
    if status == "RUNNING":
        return "running"
    if status == "STOPPED" and start == "MANUAL":
        return "idle_manual"
    if status in ("STOP_PENDING", "START_PENDING", "PAUSED"):
        return "pending"
    if start == "AUTO":
        return "stopped_auto"
    return "unknown"


def _uninstall_entries() -> list[tuple[str, str]]:
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    ]
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for hive, path in roots:
        try:
            with winreg.OpenKey(hive, path) as root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root, sub) as key:
                            name, _ = winreg.QueryValueEx(key, "DisplayName")
                            name_s = str(name)
                            low = name_s.lower()
                            if "edge client" not in low and "big-ip edge" not in low:
                                continue
                            ver = ""
                            try:
                                ver, _ = winreg.QueryValueEx(key, "DisplayVersion")
                            except OSError:
                                pass
                            key_id = name_s.lower()
                            if key_id not in seen:
                                seen.add(key_id)
                                found.append((name_s, str(ver) if ver else ""))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _vpn_adapter_registry() -> tuple[bool, str]:
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as key:
                        try:
                            desc, _ = winreg.QueryValueEx(key, "DriverDesc")
                        except OSError:
                            continue
                        if str(desc) == VPN_ADAPTER_NAME:
                            return True, "OK"
                except OSError:
                    continue
    except OSError as exc:
        return False, f"확인 실패 ({exc})"
    try:
        r = run_silent(["netsh", "interface", "show", "interface"], timeout=10)
        text = _decode(r.stdout)
        if VPN_ADAPTER_NAME in text or "F5 Networks" in text:
            return True, "OK(netsh)"
    except Exception:  # noqa: BLE001
        pass
    return False, "없음"


def _is_f5_adapter_device(dev: dict[str, object]) -> bool:
    desc = str(dev.get("description") or "").strip().lower()
    if desc == VPN_ADAPTER_NAME.lower() or desc.startswith(VPN_ADAPTER_NAME.lower() + " #"):
        return True
    ids = [str(item).strip().lower() for item in (dev.get("hardware_ids") or [])]  # type: ignore[union-attr]
    instance = str(dev.get("instance_id") or "").lower()
    return any(item == "f5_networks_vpn_adapter" or item.endswith("\\f5_networks_vpn_adapter") for item in ids) or (
        "f5_networks_vpn_adapter" in instance
    )


def _vpn_adapter_device() -> tuple[str, str, list[str]]:
    """Read the installed F5 adapter from the Plug and Play device list.

    Returns (present|missing|error|unknown, status text, evidence).
    Listing devices is read-only.
    """
    from app.diagnose import _parse_pnputil_net_devices, parse_problem_code

    try:
        proc = run_silent(["pnputil", "/enum-devices", "/class", "Net", "/ids"], timeout=20)
    except Exception as exc:  # noqa: BLE001
        return "unknown", f"확인 실패 (장치 목록: {exc})", ["장치 목록 조회 실패"]
    text = _decode(proc.stdout) + "\n" + _decode(proc.stderr)
    if proc.returncode != 0 or not text.strip():
        return "unknown", f"확인 실패 (장치 목록 종료 코드: {proc.returncode})", [
            f"pnputil 종료 코드: {proc.returncode}"
        ]
    devices = _parse_pnputil_net_devices(text)
    if not devices:
        return "unknown", "확인 실패 (네트워크 장치 목록을 읽지 못함)", ["네트워크 장치 목록 해석 실패"]
    found = [dev for dev in devices if _is_f5_adapter_device(dev)]
    if not found:
        return "missing", "장치 없음", [f"{VPN_ADAPTER_NAME}: 실제 장치 없음"]

    evidence: list[str] = []
    healthy: list[str] = []
    errors: list[str] = []
    unknown: list[str] = []
    for dev in found:
        status = str(dev.get("status") or "").strip()
        problem = str(dev.get("problem_code") or "").strip()
        low = status.lower()
        evidence.append(
            f"{VPN_ADAPTER_NAME}: 실제 장치 존재 | 상태: {status or '확인 불가'} | "
            f"오류 코드: {problem or '없음'} | 인스턴스: {dev.get('instance_id') or '-'}"
        )
        code = parse_problem_code(problem)
        has_problem = bool(code)
        disabled = any(token in low for token in ("disabled", "사용 안 함", "비활성화"))
        stopped = any(token in low for token in ("stopped", "error", "오류", "중지"))
        disconnected = any(token in low for token in ("disconnected", "연결 끊김", "연결되지 않음"))
        started = any(token in low for token in ("started", "시작됨"))
        if has_problem or disabled or stopped:
            errors.append(f"오류 (상태: {status or '확인 불가'}, 오류 코드: {problem or '없음'})")
        elif code is None:
            unknown.append(f"확인 실패 (오류 코드: {problem})")
        elif started:
            healthy.append("OK")
        elif disconnected:
            healthy.append("Disconnected")
        else:
            unknown.append(f"확인 실패 (장치 상태: {status or '확인 불가'})")
    if healthy:
        chosen = "Disconnected" if all(item == "Disconnected" for item in healthy) else "OK"
        return "present", chosen, evidence
    if errors:
        return "error", errors[0], evidence
    return "unknown", unknown[0] if unknown else "확인 실패 (장치 상태 확인 불가)", evidence


_adapter_evidence = threading.local()


def _vpn_adapter_ok() -> tuple[bool, str]:
    """Check registry registration together with the actual device and its error state."""
    registry_ok, registry_status = _vpn_adapter_registry()
    device_state, device_status, device_evidence = _vpn_adapter_device()
    registered = "등록됨" if registry_ok else registry_status
    _adapter_evidence.items = [f"{VPN_ADAPTER_NAME} 레지스트리: {registered}", *device_evidence]
    if device_state == "present":
        result = (True, device_status)
    elif device_state in ("error", "unknown"):
        result = (False, device_status)
    elif registry_status.startswith("확인 실패") and not registry_ok:
        result = (False, registry_status)
    elif registry_ok:
        _adapter_evidence.items.append(f"{VPN_ADAPTER_NAME}: 레지스트리에는 등록되어 있으나 실제 장치가 없음")
        result = (False, "레지스트리에는 등록되어 있으나 실제 장치가 없음")
    else:
        result = (False, "없음")
    _adapter_evidence.result = result
    return result


def _last_adapter_evidence() -> list[str]:
    return list(getattr(_adapter_evidence, "items", []) or [])


_vpn_adapter_ok.last_evidence = _last_adapter_evidence  # type: ignore[attr-defined]
_vpn_adapter_ok.last_result = lambda: getattr(_adapter_evidence, "result", None)  # type: ignore[attr-defined]


def _parse_service_status(service_status: str) -> tuple[str, str]:
    """Parse primary service state & start type from f5_components service_status."""
    primary = (service_status or "").split(" / 드라이버", 1)[0].strip()
    if not primary or primary == "확인 불가":
        return "ERROR", ""
    if primary == "미설치":
        return "MISSING", ""
    state = "UNKNOWN"
    for cand in ("RUNNING", "STOPPED", "UNKNOWN"):
        if cand in primary:
            state = cand
            break
    start = ""
    if "시작유형: AUTO" in primary:
        start = "AUTO"
    elif "시작유형: MANUAL" in primary:
        start = "MANUAL"
    elif "시작유형: DISABLED" in primary:
        start = "DISABLED"
    return state, start


def _home_status(status: str) -> str:
    """Map a symptom-check result to the home screen status."""
    if status in ("ok", "info"):
        return "ok"
    if status == "skip":
        return "unknown"
    if status == "suspect":
        return "warn"
    if status == "pc_issue":
        return "fail"
    return "unknown"


def check_edge_client_health() -> HealthCheck:
    from app.f5_components import (
        STATUS_INSTALLED,
        STATUS_NOT_INSTALLED,
        STATUS_UNKNOWN,
        collect_components,
    )

    reasons: list[str] = []
    details: list[str] = []
    soft: list[str] = []
    unknown_reasons: list[str] = []
    items: list[HealthItem] = []
    hard_fail = False

    f5 = resource_path("tools", "f5wininfo.exe")
    details.append(f"f5wininfo: {'사용 가능' if f5.exists() else '없음 (도구 번들)'}")

    try:
        components = collect_components()
    except Exception as exc:  # noqa: BLE001
        msg = f"F5 구성 요소 정보를 수집하지 못했습니다: {exc}"
        return HealthCheck(
            status="Unknown",
            summary="Unknown",
            reasons=[msg],
            details=[*details, msg],
            items=[HealthItem("F5 구성 요소 검사", "unknown", str(exc))],
        )

    for comp in components:
        line = f"[{comp.name}] {comp.status}"
        if comp.version:
            line += f" v{comp.version}"
        if comp.path:
            line += f" ({comp.path})"
        if comp.service_status:
            line += f" | 서비스: {comp.service_status}"
        if comp.reason:
            line += f" — {comp.reason}"
        details.append(line)

    from app import diagnose

    groups = (
        ("Edge Client 설치", diagnose.check_install_presence),
        ("필수 구성 요소", diagnose.check_component_files),
        ("F5 서비스 동작", diagnose.check_f5_services),
        ("OS VPN 서비스", diagnose.check_os_vpn_services),
        ("VPN 어댑터", diagnose.check_vpn_adapter),
        ("Windows VPN 연결 장치", diagnose.check_wan_miniport_hint),
    )
    try:
        for label, check in groups:
            try:
                result = check()
            except Exception as exc:  # noqa: BLE001
                unknown_reasons.append(f"{label} 상태를 확인할 수 없습니다. ({exc})")
                items.append(HealthItem(label, "unknown", f"확인 실패 ({exc})"))
                continue
            status = _home_status(result.status)
            evidence = list(result.evidence)
            detail = result.user_detail or result.status
            if label == "Edge Client 설치" and status == "ok":
                edge = next((c for c in components if c.name == "BIG-IP Edge Client"), None)
                if edge is not None and edge.version:
                    detail = edge.version
            items.append(HealthItem(label, status, detail, evidence))
            details.append(f"{label}: {status} — {detail}")
            if status == "fail":
                hard_fail = True
                reasons.append(detail)
            elif status == "warn":
                soft.append(detail)
            elif status == "unknown":
                unknown_reasons.append(f"{label}: {detail}")
    except Exception as exc:  # noqa: BLE001
        unknown_reasons.append(f"홈 화면 점검을 완료하지 못했습니다. ({exc})")

    if soft:
        details.extend(f"[주의] {s}" for s in soft)
    if unknown_reasons:
        details.extend(f"[확인 불가] {u}" for u in unknown_reasons)

    if hard_fail:
        return HealthCheck(
            status="Unhealthy",
            summary="Unhealthy",
            reasons=reasons or ["필수 구성 요소 누락 또는 명확한 동작 이상이 확인되었습니다."],
            details=details,
            items=items,
        )

    if soft:
        msg = "확인된 이상 징후가 있어 추가 확인이 필요합니다."
        return HealthCheck(
            status="Warning",
            summary="Warning",
            reasons=[msg, *soft, *unknown_reasons],
            details=details,
            items=items,
        )

    if unknown_reasons:
        msg = "일부 항목을 확인하지 못해 설치 상태를 아직 알 수 없어요."
        return HealthCheck(
            status="Unknown",
            summary="Unknown",
            reasons=[msg, *unknown_reasons],
            details=details,
            items=items,
        )

    return HealthCheck(
        status="Healthy",
        summary="Healthy",
        reasons=[
            "현재 검사 범위에서 설치 및 동작 관련 이상 징후가 없습니다. "
            "(실제 VPN 연결 상태는 별도 확인 필요)"
        ],
        details=details,
        items=items,
    )
