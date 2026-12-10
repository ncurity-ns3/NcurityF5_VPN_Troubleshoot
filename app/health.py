"""Edge Client install health — Healthy / Warning / Unhealthy / NotChecked."""

from __future__ import annotations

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


def _vpn_adapter_ok() -> tuple[bool, str]:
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

    by_name = {c.name: c for c in components}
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

    # 1. BIG-IP Edge Client installation
    edge = by_name.get("BIG-IP Edge Client")
    reg_entries = [c for c in components if c.name.startswith("등록: ")]
    edge_evidence: list[str] = []
    if edge is not None:
        edge_evidence.append(f"설치 상태: {edge.status}")
        if edge.version:
            edge_evidence.append(f"설치 버전: {edge.version}")
        if edge.path:
            edge_evidence.append(f"설치 경로: {edge.path}")
        if edge.reason:
            edge_evidence.append(f"판정 근거: {edge.reason}")
    if reg_entries:
        for reg in reg_entries:
            reg_name = reg.name.removeprefix("등록: ")
            edge_evidence.append(f"프로그램 등록: {reg_name}" + (f" ({reg.version})" if reg.version else ""))
    else:
        edge_evidence.append("프로그램 등록: 확인된 F5 Uninstall 항목 없음")

    if edge is None or edge.status == STATUS_UNKNOWN:
        reason = edge.reason if edge else "BIG-IP Edge Client 상태 확인 불가"
        unknown_reasons.append(f"Edge Client 설치 확인 불가: {reason}")
        items.append(HealthItem("Edge Client 설치", "unknown", reason, edge_evidence))
    elif edge.status == STATUS_NOT_INSTALLED:
        hard_fail = True
        reasons.append("BIG-IP Edge Client가 설치되어 있지 않습니다.")
        items.append(HealthItem("Edge Client 설치", "fail", "미설치", edge_evidence))
    else:
        has_reg = "Uninstall 등록" in (edge.reason or "")
        if not has_reg:
            soft.append("클라이언트 실행 파일은 있으나 프로그램 등록(BIG-IP Edge Client)이 없습니다.")
            items.append(
                HealthItem("Edge Client 설치", "warn", "실행 파일 있음 · 프로그램 등록 없음", edge_evidence)
            )
        else:
            items.append(HealthItem("Edge Client 설치", "ok", edge.version or "설치됨", edge_evidence))

    # 2. Required F5 components (installation status)
    missing_req: list[str] = []
    unknown_req: list[str] = []
    req_evidence: list[str] = []
    for name in REQUIRED_F5_COMPONENTS:
        comp = by_name.get(name)
        if comp is None:
            unknown_req.append(name)
            unknown_reasons.append(f"필수 구성 요소 확인 불가: {name}")
            req_evidence.append(f"{name}: 확인 불가 (수집 결과 없음)")
            continue
        ver_part = f" (v{comp.version})" if comp.version else ""
        reason_part = f" — {comp.reason}" if comp.reason else ""
        req_evidence.append(f"{name}: {comp.status}{ver_part}{reason_part}")
        if comp.status == STATUS_UNKNOWN:
            unknown_req.append(name)
            unknown_reasons.append(
                f"필수 구성 요소 확인 불가: {name}" + (f" ({comp.reason})" if comp.reason else "")
            )
        elif comp.status == STATUS_NOT_INSTALLED:
            hard_fail = True
            missing_req.append(name)
            reasons.append(f"필수 구성 요소가 미설치 상태입니다: {name}")

    if missing_req:
        items.append(HealthItem("필수 구성 요소", "fail", ", ".join(missing_req) + " 미설치", req_evidence))
    elif unknown_req:
        items.append(HealthItem("필수 구성 요소", "unknown", ", ".join(unknown_req) + " 확인 불가", req_evidence))
    else:
        items.append(HealthItem("필수 구성 요소", "ok", f"{len(REQUIRED_F5_COMPONENTS)}개 설치됨", req_evidence))

    # 3. F5 service runtime status (distinguish installed vs running; optional omitted != error)
    f5_svc_fail: list[str] = []
    f5_svc_warn: list[str] = []
    f5_svc_unknown: list[str] = []
    f5_svc_evidence: list[str] = []

    ci_comp = by_name.get("Component Installer")
    if ci_comp is not None:
        ci_state, ci_start = _parse_service_status(ci_comp.service_status)
        f5_svc_evidence.append(
            f"F5 Networks Component Installer (필수): {ci_comp.service_status or ci_state}"
        )
        if ci_state == "MISSING":
            hard_fail = True
            f5_svc_fail.append("ComponentInstaller 미설치")
            reasons.append("필수 서비스가 설치되어 있지 않습니다: F5 Networks Component Installer")
        elif ci_state == "ERROR":
            f5_svc_unknown.append("ComponentInstaller 확인 불가")
            unknown_reasons.append("F5 Networks Component Installer 서비스 상태를 확인할 수 없습니다.")
        elif ci_state != "RUNNING" and ci_start == "AUTO":
            hard_fail = True
            f5_svc_fail.append(f"ComponentInstaller {ci_state}")
            reasons.append(
                f"자동 시작 필수 F5 서비스가 실행 중이 아닙니다: F5 Networks Component Installer ({ci_state})"
            )
        elif ci_state != "RUNNING":
            f5_svc_warn.append(f"ComponentInstaller {ci_state}")
            soft.append(
                f"F5 서비스가 실행 중이 아닙니다: F5 Networks Component Installer ({ci_state}, {ci_start or '?'})"
            )

    for comp_name, svc_name in OPTIONAL_SERVICE_COMPONENTS:
        comp = by_name.get(comp_name)
        if comp is None or comp.status != STATUS_INSTALLED:
            f5_svc_evidence.append(f"{svc_name} (선택 · {comp_name}): 미설치")
            continue
        state, start = _parse_service_status(comp.service_status)
        f5_svc_evidence.append(f"{svc_name} (선택 · {comp_name}): {comp.service_status or state}")
        if state == "ERROR":
            f5_svc_unknown.append(f"{svc_name} 확인 불가")
            unknown_reasons.append(f"설치된 선택 서비스 상태를 확인할 수 없습니다: {svc_name}")
        elif state != "RUNNING" and start == "AUTO":
            f5_svc_warn.append(f"{svc_name} {state}")
            soft.append(f"설치된 선택 F5 서비스가 중지됨: {svc_name} ({state}, AUTO)")

    if f5_svc_fail:
        items.append(HealthItem("F5 서비스 동작", "fail", " · ".join(f5_svc_fail[:3]), f5_svc_evidence))
    elif f5_svc_warn:
        items.append(HealthItem("F5 서비스 동작", "warn", " · ".join(f5_svc_warn[:3]), f5_svc_evidence))
    elif f5_svc_unknown:
        items.append(HealthItem("F5 서비스 동작", "unknown", " · ".join(f5_svc_unknown[:3]), f5_svc_evidence))
    else:
        items.append(HealthItem("F5 서비스 동작", "ok", "실행 중", f5_svc_evidence))

    # 4. OS VPN services (shared judgment rules with diagnose.check_os_vpn_services)
    os_fail: list[str] = []
    os_warn: list[str] = []
    os_unknown: list[str] = []
    os_idle_manual: list[str] = []
    os_evidence: list[str] = []
    for svc in OS_VPN_SERVICES:
        status, start = _service_info(svc)
        verdict = classify_os_vpn_service(status, start)
        details.append(f"OS 서비스 {svc}: {status}" + (f" ({start})" if start else ""))
        os_evidence.append(f"{svc}: {status}" + (f" (시작유형: {start})" if start else ""))
        if verdict == "missing":
            hard_fail = True
            os_fail.append(f"{svc} 없음")
            reasons.append(f"VPN 관련 OS 서비스가 없습니다: {svc}")
        elif verdict == "disabled":
            hard_fail = True
            os_fail.append(f"{svc} 비활성화")
            reasons.append(f"VPN 관련 OS 서비스가 비활성화(DISABLED)되어 있습니다: {svc}")
        elif verdict == "stopped_auto":
            hard_fail = True
            os_fail.append(f"{svc} 중지(AUTO)")
            reasons.append(f"자동 시작 VPN OS 서비스가 중지되어 있습니다: {svc}")
        elif verdict == "pending":
            os_warn.append(f"{svc} {status}")
            soft.append(f"VPN OS 서비스가 전환/일시중지 상태입니다: {svc} ({status}, {start})")
        elif verdict == "unknown":
            os_unknown.append(f"{svc} 확인 불가")
            unknown_reasons.append(
                f"VPN 관련 OS 서비스 상태/시작유형을 확인할 수 없습니다: {svc} ({status}, {start or '?'})"
            )
        elif verdict == "idle_manual":
            os_idle_manual.append(svc)

    if os_fail:
        items.append(HealthItem("OS VPN 서비스", "fail", " · ".join(os_fail), os_evidence))
    elif os_warn:
        items.append(HealthItem("OS VPN 서비스", "warn", " · ".join(os_warn), os_evidence))
    elif os_unknown:
        items.append(HealthItem("OS VPN 서비스", "unknown", " · ".join(os_unknown), os_evidence))
    elif os_idle_manual:
        items.append(HealthItem("OS VPN 서비스", "ok", "정상 (수동 대기 포함)", os_evidence))
    else:
        items.append(HealthItem("OS VPN 서비스", "ok", "실행 중", os_evidence))

    # 5. VPN Adapter
    adapter_ok, adapter_status = _vpn_adapter_ok()
    details.append(f"VPN 어댑터 ({VPN_ADAPTER_NAME}): {adapter_status}")
    adapter_evidence = [f"{VPN_ADAPTER_NAME}: {adapter_status}"]
    if adapter_ok:
        items.append(HealthItem("VPN 어댑터", "ok", adapter_status, adapter_evidence))
    elif adapter_status.startswith("확인 실패"):
        unknown_reasons.append(f"VPN 어댑터 상태를 확인할 수 없습니다. ({adapter_status})")
        items.append(HealthItem("VPN 어댑터", "unknown", adapter_status, adapter_evidence))
    else:
        hard_fail = True
        reasons.append(f"F5 Networks VPN Adapter가 없거나 비정상입니다. ({adapter_status})")
        items.append(HealthItem("VPN 어댑터", "fail", adapter_status, adapter_evidence))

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
        msg = "일부 항목을 확인할 수 없어 설치 상태를 단정할 수 없습니다."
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
