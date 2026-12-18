"""Shared diagnosis engines + user-facing reports.

Disposition is an observation, not a cause and not a recovery order:
  ok            — 관찰 범위에서 이상 없음
  pc_issue      — 비정상 상태가 관찰됨 (근본 원인 단정 아님)
  suspect       — 이상 징후·원인 후보 (그 자체로 복구 지시 아님)
  needs_admin   — 계정·정책 등 담당자 확인
  unknown       — 조회 실패. 정상이나 원인 없음으로 보지 않음
  skip          — 입력 부족 등으로 검사를 수행하지 않음
  info          — 참고
Cause certainty and recovery advice are decided in app.judgment.
"""

from __future__ import annotations

import ctypes
import socket
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

from app.config import load_config
from app.health import (
    COMPONENT_EXES,
    F5_SERVICES,
    F5_VPN_CLIENT,
    OPTIONAL_SERVICE_COMPONENTS,
    OS_VPN_SERVICES,
    REQUIRED_F5_COMPONENTS,
    VPN_ADAPTER_NAME,
    _parse_service_status,
    _service_info,
    _uninstall_entries,
    _vpn_adapter_ok,
    classify_os_vpn_service,
)
from app.paths import resource_path, troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]

# ok | pc_issue | suspect | unknown | needs_admin | info | skip
Disposition = str

_COMPONENT_CACHE: list | None = None


def _get_components() -> list:
    if _COMPONENT_CACHE is not None:
        return _COMPONENT_CACHE
    from app.f5_components import collect_components

    return collect_components()


@dataclass
class CheckResult:
    id: str
    user_label: str
    status: Disposition
    user_detail: str
    tech_detail: str = ""
    fix_hint: str = ""
    # Recovery action id from app.user_symptoms.RECOVERY_ACTIONS
    fix_action: str = ""
    # blocks dependent checks when True (e.g. DNS fail → skip HTTPS)
    blocks_followup: bool = False
    evidence: list[str] = field(default_factory=list)
    # Structured facts for judgment. Empty when a check does not classify that dimension.
    # install_state: absent | installed | partial | unknown
    # component_gap / binary_gap: missing | none | unknown
    # adapter_state: missing | present | unknown
    # service_presence: missing | installed | unknown
    # start_type: auto | manual | disabled | unknown
    # runtime: stopped | running | pending | unknown
    # installer_service: available | unknown
    # cert_defect: signing_error ; evidence_target: file name
    # skip_reason: input_missing | predecessor | environment | optional
    facts: dict[str, str] = field(default_factory=dict)


@dataclass
class DiagnosisReport:
    symptom_id: str
    symptom_title: str
    results: list[CheckResult] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    cancelled: bool = False
    # Filled by run_diagnosis. Manual reports can leave this empty; judge() rebuilds it.
    judgment: object | None = None
    # Recovery attempts and reboot hold, filled before a support report is saved.
    recovery_notes: list[str] = field(default_factory=list)

    def _of(self, *statuses: str) -> list[CheckResult]:
        return [r for r in self.results if r.status in statuses]

    def counts(self) -> dict[str, int]:
        """Aggregate executed checks only (excludes general 'info' and 'skip')."""
        return {
            "ok": len(self._of("ok")),
            "warn": len(self._of("suspect")),
            "fail": len(self._of("pc_issue")),
            "unknown": len(self._of("unknown")),
            "skip": len(self._of("skip")),
            "needs_admin": len(self._of("needs_admin")),
            "info": len(self._of("info")),
        }

    @property
    def has_pc_issue(self) -> bool:
        return bool(self._of("pc_issue"))

    @property
    def has_suspect(self) -> bool:
        return bool(self._of("suspect"))

    @property
    def has_unknown(self) -> bool:
        return bool(self._of("unknown"))

    @property
    def has_needs_admin(self) -> bool:
        return bool(self._of("needs_admin"))

    @property
    def has_material_skip(self) -> bool:
        """True when a core/blocked check was skipped (not pure guidance)."""
        return any(
            r.status == "skip" and not r.id.endswith("_hint") and r.id not in (
                "policy_internet_note",
                "slow_scope_note",
                "auth_policy_guidance",
                "update_fail_hint",
                "leftover_install",
                # Optional destination — empty address is not an input failure
                "internal_target_user",
                "internal_target_config",
                "dns_user_target",
                "tcp_user_target",
                "https_user_target",
                "latency_user_target",
                "dns_internal",
                "https_internal",
            )
            for r in self.results
        )

    def headline(self) -> str:
        if self.cancelled:
            return "진단이 중지되어 결과가 완전하지 않습니다"
        if self.has_pc_issue:
            return "PC에서 확인된 문제가 있습니다"
        if self.has_needs_admin:
            return "고객사 VPN 담당자 확인이 필요할 수 있습니다"
        if self.has_suspect:
            return "추가 확인이 필요한 항목이 있습니다"
        if self.has_unknown:
            return "일부 항목을 확인할 수 없었습니다"
        if self.has_material_skip:
            return "기본 점검은 끝났으나 일부 핵심 항목은 확인하지 못했습니다"
        if self.cancelled:
            return "진단이 중지되었습니다"
        return "실행한 검사에서는 PC 측 이상이 확인되지 않았습니다"

    def summary(self) -> str:
        for st in ("pc_issue", "needs_admin", "suspect", "unknown"):
            items = self._of(st)
            if items:
                return items[0].user_detail
        skips = [r for r in self._of("skip") if not r.id.endswith("_hint")]
        if skips:
            return (
                f"{skips[0].user_detail} "
                "검사 결과가 정상이어도 미검사 항목이 있으면 실제 문제가 남아 있을 수 있습니다."
            )
        return (
            "실행한 자동 진단 범위에서는 PC 측 이상이 확인되지 않았습니다. "
            "검사 결과가 정상이어도 실제 VPN 사용에 문제가 있을 수 있습니다. "
            "증상이 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요."
        )

    def recommended_fix(self) -> str:
        """Advice from the judgment engine. Check fix_hint is not a recommendation."""
        from app.judgment import CaseJudgment, judge

        if self.cancelled:
            return "진단이 중지되어 복구를 권하지 않습니다."
        case = self.judgment if isinstance(self.judgment, CaseJudgment) else judge(self)
        if not case.advice:
            return "현재 진단에서 실행을 권하는 복구는 없습니다."
        return "\n".join(f"- {item.spec.title}: {item.reason}" for item in case.advice)


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _run(cmd: list[str], timeout: int = 12) -> tuple[int, str]:
    try:
        r = run_silent(cmd, timeout=timeout)
        return r.returncode, _decode(r.stdout) + _decode(r.stderr)
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


# ----- engines -----

def check_install_presence(_log: LogFn | None = None) -> CheckResult:
    from app.f5_components import STATUS_INSTALLED, STATUS_NOT_INSTALLED

    comps = _get_components()
    by_name = {c.name: c for c in comps}
    edge = by_name.get("BIG-IP Edge Client")
    reg_entries = [c for c in comps if c.name.startswith("등록: ")]
    ev: list[str] = []
    if edge:
        ev.append(f"설치 상태: {edge.status}")
        if edge.version:
            ev.append(f"설치 버전: {edge.version}")
        if edge.path:
            ev.append(f"설치 경로: {edge.path}")
        if edge.reason:
            ev.append(f"판정 근거: {edge.reason}")
    for reg in reg_entries:
        ev.append(f"프로그램 등록: {reg.name.removeprefix('등록: ')}" + (f" ({reg.version})" if reg.version else ""))

    if edge is None or edge.status not in (STATUS_INSTALLED, STATUS_NOT_INSTALLED):
        return CheckResult(
            "install_presence",
            "Edge Client 설치 상태",
            "unknown",
            "Edge Client 설치 상태를 명확히 확인할 수 없습니다.",
            edge.reason if edge else "no component info",
            "설치 여부를 확인하지 못했습니다. 추가 확인이 필요합니다.",
            evidence=ev,
            facts={"install_state": "unknown"},
        )
    if edge.status == STATUS_INSTALLED:
        has_reg = "Uninstall 등록" in (edge.reason or "")
        if not has_reg:
            return CheckResult(
                "install_presence",
                "Edge Client 설치 상태",
                "suspect",
                "실행 파일은 있으나 프로그램 등록(BIG-IP Edge Client)이 확인되지 않습니다.",
                edge.reason,
                "설치 상태가 불완전할 수 있습니다. 삭제 후 재설치를 권장합니다.",
                fix_action="reinstall_edge_client",
                evidence=ev,
                facts={"install_state": "partial"},
            )
        ver_bit = f" (v{edge.version})" if edge.version else ""
        return CheckResult(
            "install_presence",
            "Edge Client 설치 상태",
            "ok",
            f"BIG-IP Edge Client가 설치되어 있습니다{ver_bit}.",
            edge.reason,
            evidence=ev,
            facts={"install_state": "installed"},
        )
    return CheckResult(
        "install_presence",
        "Edge Client 설치 상태",
        "pc_issue",
        "BIG-IP Edge Client가 설치되어 있지 않습니다.",
        edge.reason,
        "아래 「Edge Client 설치 파일 실행」으로 설치를 진행하세요.",
        fix_action="launch_installer",
        evidence=ev,
        facts={"install_state": "absent"},
    )


def check_component_files(_log: LogFn | None = None) -> CheckResult:
    from app.f5_components import STATUS_NOT_INSTALLED, STATUS_UNKNOWN

    by_name = {c.name: c for c in _get_components()}
    missing: list[str] = []
    damaged: list[str] = []
    unknowns: list[str] = []
    ev: list[str] = []
    for name in REQUIRED_F5_COMPONENTS:
        comp = by_name.get(name)
        if comp is None or comp.status == STATUS_UNKNOWN:
            unknowns.append(name)
            ev.append(f"{name}: 확인 불가" + (f" — {comp.reason}" if comp and comp.reason else ""))
        elif comp.status == STATUS_NOT_INSTALLED:
            missing.append(name)
            ev.append(f"{name}: 미설치 — {comp.reason}")
        else:
            ver = f" (v{comp.version})" if comp.version else ""
            reason = comp.reason or ""
            if "손상" in reason or "corrupt" in reason.lower():
                damaged.append(name)
                ev.append(f"{name}: 설치됨·손상{ver} — {reason}")
            else:
                ev.append(f"{name}: 설치됨{ver} — {reason}")

    tech = f"missing={missing}, damaged={damaged}, unknown={unknowns}"
    if missing:
        return CheckResult(
            "component_files",
            "F5 필수 구성 요소",
            "pc_issue",
            f"필수 구성 요소가 설치되어 있지 않습니다: {', '.join(missing)}. "
            "미설치이며, 파일 손상으로 보지 않습니다.",
            tech,
            "제품이 설치되어 있다면 삭제 후 재설치를 검토합니다. 정상인 다른 구성 요소는 지우지 않습니다.",
            fix_action="reinstall_edge_client",
            evidence=ev,
            facts={"component_gap": "missing"},
        )
    if damaged:
        return CheckResult(
            "component_files",
            "F5 필수 구성 요소",
            "pc_issue",
            f"필수 구성 요소는 등록되어 있으나 파일이 손상되었습니다: {', '.join(damaged)}.",
            tech,
            "손상된 구성 요소가 확인된 경우에만 삭제 후 재설치를 검토합니다.",
            fix_action="reinstall_edge_client",
            evidence=ev,
            facts={"component_gap": "damaged"},
        )
    if unknowns:
        return CheckResult(
            "component_files",
            "F5 필수 구성 요소",
            "unknown",
            f"일부 필수 구성 요소를 확인할 수 없습니다: {', '.join(unknowns)}",
            tech,
            "일부 구성 요소를 확인하지 못했습니다. 추가 확인이 필요합니다.",
            evidence=ev,
            facts={"component_gap": "unknown"},
        )
    return CheckResult(
        "component_files",
        "F5 필수 구성 요소",
        "ok",
        f"필수 구성 요소 {len(REQUIRED_F5_COMPONENTS)}개가 모두 설치되어 있습니다.",
        tech,
        evidence=ev,
        facts={"component_gap": "none"},
    )


def check_client_binary(_log: LogFn | None = None) -> CheckResult:
    from app.f5_components import STATUS_INSTALLED, STATUS_UNKNOWN

    by_name = {c.name: c for c in _get_components()}
    edge = by_name.get("BIG-IP Edge Client")
    if edge and edge.status == STATUS_INSTALLED and edge.path:
        return CheckResult(
            "client_binary",
            "실행 파일",
            "ok",
            "VPN 프로그램 실행 파일이 확인되었습니다.",
            edge.path,
            "실행이 안 되면 F5 프로세스를 재시작해 보세요.",
            evidence=[f"경로: {edge.path}", f"버전: {edge.version or '-'}"],
            facts={"binary_gap": "none"},
        )
    if edge and edge.status == STATUS_UNKNOWN:
        return CheckResult(
            "client_binary",
            "실행 파일",
            "unknown",
            "실행 파일 상태를 명확히 확인할 수 없습니다.",
            edge.reason,
            "Edge Client 삭제 후 재설치를 검토하세요.",
            fix_action="reinstall_edge_client",
            evidence=[edge.reason],
            facts={"binary_gap": "unknown"},
        )
    return CheckResult(
        "client_binary",
        "실행 파일",
        "pc_issue",
        "VPN 프로그램 실행 파일(f5fpclientW.exe)을 찾을 수 없습니다.",
        str(F5_VPN_CLIENT),
        "Edge Client 삭제 후 재설치를 실행하세요.",
        fix_action="reinstall_edge_client",
        evidence=[f"확인 경로: {F5_VPN_CLIENT} (없음)"],
        facts={"binary_gap": "missing"},
    )


def check_installer_signature(_log: LogFn | None = None) -> CheckResult:
    """Informational only — external Authenticode is not an install gate."""
    from app.edge_install import _authenticode, installer_search_dir, list_installer_candidates

    cands = list_installer_candidates(with_version=False)
    folder = installer_search_dir()
    if not cands:
        return CheckResult(
            "installer_signature",
            "설치 파일 확인",
            "skip",
            "실행 파일과 같은 폴더에 설치 후보(.exe/.msi)가 없습니다.",
            f"search_dir={folder}",
            "고객사 배포 설치 파일을 프로그램과 같은 폴더에 두거나, 재설치 시 「찾아보기」로 선택하세요.",
            facts={"skip_reason": "optional"},
        )

    notes: list[str] = []
    for c in cands[:8]:
        status, subject, _msg = _authenticode(c.path)[:3]
        if status == "Valid":
            bit = f"{c.path.name}: 외부 서명 Valid"
            if subject:
                bit += f" ({subject})"
            notes.append(bit)
        elif status == "NotSigned" or not status:
            notes.append(
                f"{c.path.name}: 외부 서명 없음/미확인 — Customized Edge Client에서 정상일 수 있음"
            )
        else:
            notes.append(
                f"{c.path.name}: 외부 서명 상태 {status} (참고용, 설치 차단 사유 아님)"
            )

    tech = "; ".join(notes)
    return CheckResult(
        "installer_signature",
        "설치 파일 확인",
        "ok",
        f"설치 후보 {len(cands)}개 확인. 외부 Authenticode는 참고용이며 설치 필수 조건이 아닙니다.",
        tech,
        "재설치 전에 고객사 배포 VPN 설치 파일인지 확인한 뒤 선택하세요.",
    )


def _cert_thumbprint_present(
    expected_sha256: str,
    expected_sha1: str,
    store: str,
    user: bool,
) -> bool | None:
    """Detect exact certificate by cryptographic thumbprint via certutil (same hashes as install_root_certs).

    Returns None when certutil fails/times out so store query failure is never confused with missing.
    """
    cmd = ["certutil", "-user", "-store", store] if user else ["certutil", "-store", store]
    try:
        r = run_silent(cmd, timeout=25)
    except Exception:  # noqa: BLE001
        return None
    if r.returncode != 0:
        return None
    out = _decode(r.stdout)
    compact = out.replace(" ", "").replace(":", "").upper()
    if expected_sha256 and expected_sha256.upper() in compact:
        return True
    if expected_sha1 and expected_sha1.upper() in compact:
        return True
    return False


def _sectigo_signing_error_evidence():
    """Signature judgment for the installer the user selected, or None.

    Candidates that were only found beside the program are not a confirmed cause.
    An installed client without a selected installer is not a Sectigo defect.
    """
    from app.edge_install import peek_pending_installer, verify_installer_file
    from app.install_diagnostics import SignatureJudgment, classify_signature, signature_fields

    pending = peek_pending_installer()
    if pending is None:
        if F5_VPN_CLIENT.exists():
            return None
        return None
    try:
        verified = verify_installer_file(pending, include_signature_info=True)
    except Exception:  # noqa: BLE001
        return SignatureJudgment(path_name=pending.name, kind="query")
    status, signer, chain = signature_fields(list(verified.details or []))
    return classify_signature(
        status,
        signer=signer,
        chain=chain,
        path_name=pending.name,
    )


def check_cert_sectigo_chain(_log: LogFn | None = None) -> CheckResult:
    """Check Machine + CurrentUser Root/CA using exact official thumbprints shared with install_root_certs.

    - Store query failure -> 'unknown'
    - Present (exact SHA-256/SHA-1 match) -> 'ok'
    - Absent WITHOUT confirmed Sectigo signing-trust error -> 'info' (never pc_issue / no auto-recommend)
    - Absent WITH confirmed Sectigo signing-trust error -> 'pc_issue' (fix_action='install_root_certs')
    """
    from app.actions import CERT_SPECS

    root_spec = CERT_SPECS[0]
    ca_spec = CERT_SPECS[1]
    _, root_store, _, root_sha256, root_sha1, _, _ = root_spec
    _, ca_store, _, ca_sha256, ca_sha1, _, _ = ca_spec

    root_m = _cert_thumbprint_present(root_sha256, root_sha1, root_store, user=False)
    root_u = _cert_thumbprint_present(root_sha256, root_sha1, root_store, user=True)
    ca_m = _cert_thumbprint_present(ca_sha256, ca_sha1, ca_store, user=False)
    ca_u = _cert_thumbprint_present(ca_sha256, ca_sha1, ca_store, user=True)
    tech = (
        f"root_machine={root_m}, root_user={root_u}, ca_machine={ca_m}, ca_user={ca_u}, "
        f"root_sha256={root_sha256[:16]}…, ca_sha256={ca_sha256[:16]}…"
    )

    root_ok = (root_m is True) or (root_u is True)
    ca_ok = (ca_m is True) or (ca_u is True)
    signing = _sectigo_signing_error_evidence()
    evidence_target = getattr(signing, "path_name", "") if signing else ""
    sectigo_trust = bool(signing and getattr(signing, "sectigo_related", False) and getattr(signing, "kind", "") == "sectigo_trust")
    if root_ok and ca_ok:
        if sectigo_trust:
            return CheckResult(
                "cert_sectigo_chain",
                "코드 서명 인증서 (Sectigo)",
                "pc_issue",
                f"공식 지문과 일치하는 Sectigo 인증서는 있으나, 선택한 설치 파일의 서명 신뢰 오류가 남아 있습니다 ({evidence_target}).",
                tech,
                "인증서를 다시 설치하거나 설치 파일을 바로 실행하지 않습니다. 진단 자료를 저장해 주세요.",
                evidence=[tech, f"서명 오류 근거: {evidence_target} {getattr(signing, 'status', '')}"],
                facts={
                    "cert_defect": "trust_remains",
                    "evidence_target": evidence_target,
                    "trust_blocks_followup": "yes",
                },
            )
        return CheckResult(
            "cert_sectigo_chain",
            "코드 서명 인증서 (Sectigo)",
            "ok",
            "Sectigo 코드 서명 인증서(Root R46 / CA EV R36)가 공식 지문과 일치하게 확인되었습니다.",
            tech,
            evidence=[tech],
        )

    root_unknown = (not root_ok) and (root_m is None or root_u is None)
    ca_unknown = (not ca_ok) and (ca_m is None or ca_u is None)
    if root_unknown or ca_unknown:
        return CheckResult(
            "cert_sectigo_chain",
            "코드 서명 인증서 (Sectigo)",
            "unknown",
            "Windows 인증서 저장소 일부를 조회하지 못해 Sectigo 인증서 설치 여부를 확정할 수 없습니다.",
            tech,
            "권한 또는 certutil 실행 상태를 확인한 뒤 다시 진단해 주세요.",
            evidence=[tech],
        )

    missing = []
    if not root_ok:
        missing.append("루트 인증서(Root R46)")
    if not ca_ok:
        missing.append("중간 인증서(CA EV R36)")

    if sectigo_trust:
        return CheckResult(
            "cert_sectigo_chain",
            "코드 서명 인증서 (Sectigo)",
            "pc_issue",
            f"선택한 설치 파일({evidence_target})의 서명 체인이 Sectigo와 연결되어 있고 {', '.join(missing)}가 없습니다.",
            tech,
            "「Sectigo 코드 서명 인증서 설치」를 실행한 뒤 설치를 다시 시도해 주세요.",
            fix_action="install_root_certs",
            evidence=[tech, f"서명 상태: {getattr(signing, 'status', '')}", f"서명자: {getattr(signing, 'signer', '')}"],
            facts={
                "cert_defect": "signing_error",
                "evidence_target": evidence_target,
                "trust_blocks_followup": "yes",
            },
        )
    if signing is not None and getattr(signing, "kind", "") in (
        "unknown_error",
        "revocation_check",
        "query",
        "unrelated_trust",
        "revoked",
    ):
        return CheckResult(
            "cert_sectigo_chain",
            "코드 서명 인증서 (Sectigo)",
            "suspect",
            "서명 오류가 있으나 Sectigo 공식 인증서 누락과 바로 연결되지 않습니다. 인증서를 설치하지 않습니다.",
            tech,
            "진단 자료를 저장해 서명 상태와 인증서 체인을 추가로 확인해 주세요.",
            fix_action="collect_logs",
            evidence=[tech, f"판정: {getattr(signing, 'kind', '')}", f"상태: {getattr(signing, 'status', '')}"],
            facts={"cert_defect": "insufficient", "evidence_target": evidence_target},
        )

    # No evidence that Sectigo code-signing cert is actually needed -> informational only (NOT pc_issue)
    return CheckResult(
        "cert_sectigo_chain",
        "코드 서명 인증서 (Sectigo)",
        "info",
        f"참고: Sectigo 코드 서명 인증서({', '.join(missing)})가 저장소에 없으나, "
        "현재 환경에서 코드 서명 신뢰 오류가 확인되지 않아 필수 조치 대상이 아닙니다. "
        "(VPN 로그인 인증과는 무관하며, Sectigo 서명 배포본 설치 오류 시에만 필요합니다.)",
        tech,
        evidence=[tech],
    )


def check_windows_installer(_log: LogFn | None = None) -> CheckResult:
    from app.install_diagnostics import parse_service_start

    code, out = _run(["sc", "query", "msiserver"], timeout=8)
    _qc_code, qc_out = _run(["sc", "qc", "msiserver"], timeout=8)
    start = parse_service_start(qc_out)
    visible = "RUNNING" in out or "STOPPED" in out
    if start == "disabled":
        return CheckResult(
            "windows_installer",
            "Windows 설치 기능",
            "suspect",
            "Windows Installer 서비스 시작 유형이 사용 안 함입니다. 시작 유형은 바꾸지 않습니다.",
            out.splitlines()[0] if out else f"code={code}",
            "고객사 정책으로 비활성화된 경우 담당자에게 확인해 주세요.",
            facts={"installer_service": "disabled"},
        )
    if visible:
        return CheckResult(
            "windows_installer",
            "Windows 설치 기능",
            "ok",
            "Windows 설치 기능은 사용 가능한 상태입니다.",
            out.splitlines()[0] if out else f"code={code}",
            facts={"installer_service": "available", "installer_start": start or "unspecified"},
        )
    return CheckResult(
        "windows_installer",
        "Windows 설치 기능",
        "suspect",
        "Windows 설치 기능 상태를 확인하지 못했습니다.",
        out,
        "PC를 다시 시작한 뒤 설치를 재시도해 보세요.",
        facts={"installer_service": "unknown"},
    )


def check_install_transaction(_log: LogFn | None = None) -> CheckResult:
    """Another Windows Installer transaction. Does not stop msiexec."""
    from app.edge_install import MSI_STATE_BUSY, MSI_STATE_UNKNOWN, _msiexec_busy

    state, detail = _msiexec_busy()
    if state == MSI_STATE_BUSY:
        return CheckResult(
            "install_transaction",
            "다른 설치 작업",
            "pc_issue",
            "다른 Windows 설치 작업이 진행 중입니다. 설치 프로그램을 강제로 종료하지 않습니다.",
            detail,
            "진행 중인 설치가 끝난 뒤 이 진단을 다시 실행해 주세요.",
            evidence=[detail],
            facts={"installer_busy": "yes"},
        )
    if state == MSI_STATE_UNKNOWN:
        return CheckResult(
            "install_transaction",
            "다른 설치 작업",
            "unknown",
            "다른 설치 작업이 진행 중인지 확인하지 못했습니다.",
            detail,
            evidence=[detail],
            facts={"installer_busy": "unknown"},
        )
    return CheckResult(
        "install_transaction",
        "다른 설치 작업",
        "ok",
        "진행 중인 Windows 설치 작업은 확인되지 않았습니다.",
        detail,
        facts={"installer_busy": "no"},
    )


def check_install_reboot_wait(_log: LogFn | None = None) -> CheckResult:
    """F5-related reboot pending only. Other products' pending renames are not the cause."""
    from app.edge_install import _is_f5_related_path, read_pending_file_rename_operations

    try:
        pairs = read_pending_file_rename_operations()
    except OSError as exc:
        return CheckResult(
            "install_reboot_wait",
            "재부팅 대기",
            "unknown",
            "재부팅 대기 목록을 읽지 못했습니다.",
            str(exc),
            facts={"reboot_block": "unknown"},
        )
    f5_paths = [src for src, dst in pairs if _is_f5_related_path(src) or _is_f5_related_path(dst)]
    other = len(pairs) - len(f5_paths)
    if f5_paths:
        shown = ", ".join(f5_paths[:3])
        return CheckResult(
            "install_reboot_wait",
            "재부팅 대기",
            "pc_issue",
            f"F5 관련 파일 변경이 재부팅 대기 중입니다 ({len(f5_paths)}건).",
            shown,
            "PC를 다시 시작한 뒤 설치를 다시 진단해 주세요. 다른 프로그램의 재부팅 대기만으로는 설치를 막지 않습니다.",
            evidence=f5_paths[:5],
            facts={"reboot_block": "f5"},
        )
    if other:
        return CheckResult(
            "install_reboot_wait",
            "재부팅 대기",
            "info",
            f"F5와 관련 없는 재부팅 대기 {other}건이 있습니다. F5 설치 실패의 원인으로 보지 않습니다.",
            f"other_pending={other}",
            facts={"reboot_block": "other"},
        )
    return CheckResult(
        "install_reboot_wait",
        "재부팅 대기",
        "ok",
        "F5 관련 재부팅 대기는 없습니다.",
        "pending=0",
        facts={"reboot_block": "no"},
    )


def check_install_storage(_log: LogFn | None = None) -> CheckResult:
    from app.install_diagnostics import probe_install_storage

    kind, detail = probe_install_storage()
    if kind == "temp":
        return CheckResult(
            "install_storage",
            "디스크와 TEMP",
            "pc_issue",
            "설치에 필요한 TEMP 폴더에 쓸 수 없습니다. 사용자 파일은 삭제하지 않습니다.",
            detail,
            "TEMP 권한과 디스크 공간을 확인한 뒤 다시 진단해 주세요.",
            evidence=[detail],
            facts={"storage_block": "temp"},
        )
    if kind == "disk":
        return CheckResult(
            "install_storage",
            "디스크와 TEMP",
            "pc_issue",
            "시스템 디스크 여유 공간이 2GB 미만입니다.",
            detail,
            "여유 공간을 확보한 뒤 다시 진단해 주세요. 설치 파일을 임의로 지우지 않습니다.",
            evidence=[detail],
            facts={"storage_block": "disk"},
        )
    if kind == "unknown":
        return CheckResult(
            "install_storage",
            "디스크와 TEMP",
            "unknown",
            "디스크 또는 TEMP 상태를 확인하지 못했습니다.",
            detail,
            facts={"storage_block": "unknown"},
        )
    return CheckResult(
        "install_storage",
        "디스크와 TEMP",
        "ok",
        "TEMP에 쓸 수 있고 시스템 디스크 여유 공간도 충분합니다.",
        detail,
        facts={"storage_block": "no"},
    )


def check_msi_product_events(_log: LogFn | None = None) -> CheckResult:
    """MsiInstaller events. Only a timed F5 failure is an install-failure cause."""
    from app.install_diagnostics import classify_install_events, current_issue_time

    code, body = _run(
        [
            "wevtutil",
            "qe",
            "Application",
            "/q:*[System[Provider[@Name='MsiInstaller'] and (EventID=11708 or EventID=10005)]]",
            "/c:30",
            "/f:xml",
            "/rd:true",
        ],
        timeout=20,
    )
    if code != 0 and not body.strip():
        return CheckResult(
            "msi_product_events",
            "MSI 설치 이벤트",
            "unknown",
            "MsiInstaller 이벤트를 조회하지 못했습니다.",
            body[:300],
            facts={"msi_related": "unknown"},
        )
    judged = classify_install_events(body, current_issue_time())
    if judged.f5_errors:
        return CheckResult(
            "msi_product_events",
            "MSI 설치 이벤트",
            "pc_issue",
            "장애 시각과 맞는 F5 설치 실패 이벤트가 있습니다. 다른 프로그램의 설치 오류는 제외했습니다.",
            judged.f5_errors[0],
            "관련 로그를 저장해 주세요. 이 이벤트만으로 제품을 삭제하지는 않습니다.",
            fix_action="collect_logs",
            evidence=judged.f5_errors[:3],
            facts={"msi_related": "f5", "evidence_target": "MsiInstaller"},
        )
    if not judged.time_known and judged.untimed:
        return CheckResult(
            "msi_product_events",
            "MSI 설치 이벤트",
            "info",
            "F5 설치 이벤트가 있으나 장애 시각을 알 수 없어 이번 실패의 원인으로 단정하지 않습니다.",
            f"untimed={judged.untimed}, unrelated={judged.unrelated}",
            facts={"msi_related": "untimed"},
        )
    return CheckResult(
        "msi_product_events",
        "MSI 설치 이벤트",
        "ok",
        "장애 시각에 해당하는 F5 설치 실패 이벤트는 없습니다.",
        f"unrelated={judged.unrelated}, untimed={judged.untimed}",
        facts={"msi_related": "no"},
    )


def check_security_install_block(_log: LogFn | None = None) -> CheckResult:
    """Block only a matching file on a block event ID inside the issue window."""
    from app.edge_install import peek_pending_installer
    from app.install_diagnostics import current_issue_time, judge_security_block, read_security_event_xml

    pending = peek_pending_installer()
    body, failed = read_security_event_xml(lambda cmd: _run(cmd, timeout=20))
    judged = judge_security_block(body, query_failed=failed, path=pending)
    if judged.query_failed:
        return CheckResult(
            "security_install_block",
            "보안 정책의 설치 차단",
            "unknown",
            "보안 정책 이벤트를 조회하지 못했습니다. 보안 프로그램을 끄지는 않습니다.",
            "",
            facts={"security_block": "unknown"},
        )
    if judged.block_evidence:
        target = pending.name if pending is not None else "F5"
        return CheckResult(
            "security_install_block",
            "보안 정책의 설치 차단",
            "needs_admin",
            "장애 대상 파일이 보안 정책에 차단된 기록이 있습니다. 정책을 바꾸지 않으며 설치와 재설치를 보류합니다.",
            judged.block_evidence,
            "진단 자료를 저장해 고객사 보안 담당자에게 예외 확인을 요청해 주세요.",
            evidence=[judged.block_evidence],
            facts={"security_block": "yes", "evidence_target": target},
        )
    if judged.untimed and current_issue_time() is None:
        return CheckResult(
            "security_install_block",
            "보안 정책의 설치 차단",
            "info",
            "과거 차단 기록이 있어도 장애 시각을 모르면 이번 장애의 원인으로 확정하지 않습니다.",
            f"untimed={judged.untimed}",
            facts={"security_block": "no"},
        )
    return CheckResult(
        "security_install_block",
        "보안 정책의 설치 차단",
        "info",
        "허용·감사 기록이나 보안 제품이 설치되어 있다는 사실만으로는 차단으로 보지 않습니다.",
        f"allow={judged.allows}, audit={judged.audits}, untimed={judged.untimed}",
        facts={"security_block": "no"},
    )


def check_installer_file_health(_log: LogFn | None = None) -> CheckResult:
    """Selected installer is a gate. Other candidates are notes only."""
    from app.edge_install import list_installer_candidates, peek_pending_installer, verify_installer_file
    from app.install_diagnostics import classify_signature, signature_fields

    pending = peek_pending_installer()

    def _one(path: Path):
        verified = verify_installer_file(path, include_signature_info=True)
        if not verified.ok:
            kind = "denied" if "접근" in verified.reason else "corrupt"
            return kind, verified.reason or kind, None
        status, signer, chain = signature_fields(list(verified.details or []))
        judgment = classify_signature(status, signer=signer, chain=chain, path_name=path.name)
        return "ok", "", judgment

    if pending is not None:
        kind, reason, judgment = _one(pending)
        if kind in ("corrupt", "denied"):
            return CheckResult(
                "installer_file_health",
                "설치 파일 접근",
                "pc_issue",
                f"선택한 파일 {pending.name}: {reason}",
                reason,
                "이 파일로는 설치하거나 기존 제품을 삭제하지 않습니다.",
                evidence=[reason],
                facts={"installer_file": kind, "evidence_target": pending.name, "installer_scope": "selected"},
            )
        if judgment is not None and judgment.blocks_execution:
            return CheckResult(
                "installer_file_health",
                "설치 파일 접근",
                "pc_issue",
                f"선택한 파일 {pending.name}의 서명 상태({judgment.status})로 설치와 삭제를 진행하지 않습니다.",
                judgment.status,
                "다른 설치 후보의 오류는 이 판정에 쓰지 않습니다.",
                evidence=[f"{pending.name}: {judgment.kind}"],
                facts={
                    "installer_file": "trust",
                    "evidence_target": pending.name,
                    "trust_blocks_followup": "yes",
                    "installer_scope": "selected",
                },
            )
        note = "외부 서명이 없어도 그것만으로 오류가 아닙니다." if judgment and judgment.kind == "unsigned" else "선택한 설치 파일은 열 수 있습니다."
        return CheckResult(
            "installer_file_health",
            "설치 파일 접근",
            "ok",
            note,
            pending.name,
            facts={"installer_file": "ok", "evidence_target": pending.name, "installer_scope": "selected"},
        )

    try:
        targets = [cand.path for cand in list_installer_candidates(with_version=False)[:3]]
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "installer_file_health",
            "설치 파일 접근",
            "unknown",
            "설치 파일 목록을 확인하지 못했습니다.",
            str(exc),
            facts={"installer_file": "unknown"},
        )
    if not targets:
        return CheckResult(
            "installer_file_health",
            "설치 파일 접근",
            "skip",
            "진단 프로그램 옆에 설치 파일이 없습니다. 파일 없음만으로 설치 실패 원인으로 보지 않습니다.",
            "",
            facts={"skip_reason": "optional", "installer_file": "absent"},
        )
    notes: list[str] = []
    flagged = False
    for path in targets:
        kind, reason, judgment = _one(path)
        if kind != "ok" or (judgment is not None and judgment.blocks_execution):
            flagged = True
            notes.append(f"{path.name}: 선택하지 않은 후보 ({reason or (judgment.status if judgment else kind)})")
        elif judgment is not None and judgment.kind == "unsigned":
            notes.append(f"{path.name}: 외부 서명 없음 — Customized Edge Client에서 정상일 수 있음")
        else:
            notes.append(f"{path.name}: 접근 가능")
    if flagged:
        return CheckResult(
            "installer_file_health",
            "설치 파일 접근",
            "info",
            "선택하지 않은 설치 후보에 문제가 있습니다. 그 후보 때문에 다른 설치 파일 사용을 막지 않습니다.",
            "; ".join(notes),
            evidence=notes,
            facts={"installer_file": "unselected", "installer_scope": "candidate"},
        )
    return CheckResult(
        "installer_file_health",
        "설치 파일 접근",
        "ok",
        "확인한 설치 후보는 열 수 있습니다. 파일을 선택하면 그 파일만 다시 검사합니다.",
        "; ".join(notes),
        evidence=notes,
        facts={"installer_file": "ok", "installer_scope": "candidate"},
    )


def check_app_launch_crash(_log: LogFn | None = None) -> CheckResult:
    """Crash or security block of the VPN executable. A running process is not restarted."""
    from app.install_diagnostics import classify_launch_events, current_issue_time
    from app.vpn_monitor import _f5_process_running

    running = _f5_process_running()
    code, body = _run(
        [
            "wevtutil",
            "qe",
            "Application",
            "/q:*[System[Provider[@Name='Application Error']]]",
            "/c:20",
            "/f:text",
            "/rd:true",
        ],
        timeout=20,
    )
    judged = classify_launch_events(body, current_issue_time()) if body.strip() else classify_launch_events("", None)
    if running is True:
        note = ""
        if judged.block_evidence:
            note = f" 이전 차단 기록은 현재 실행 중인 프로세스의 재시작 근거로 쓰지 않습니다. {judged.block_evidence}"
        elif judged.crash_modules:
            note = f" 이전 충돌 기록({judged.crash_modules[0]})은 현재 실행 중인 프로세스의 재시작 근거로 쓰지 않습니다."
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "ok" if not note else "info",
            "VPN 프로그램 프로세스가 실행 중입니다. 실행 중인 프로세스나 서비스를 다시 시작하지 않습니다." + note,
            "process=running",
            facts={"launch_crash": "running"},
        )
    if code != 0 and not body.strip():
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "unknown",
            "응용 프로그램 오류 기록을 조회하지 못했습니다.",
            body[:300],
            facts={"launch_crash": "unknown"},
        )
    judged = classify_launch_events(body, current_issue_time())
    if judged.block_evidence:
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "needs_admin",
            "VPN 실행 파일이 보안 정책에 의해 차단된 기록이 있습니다. 보안 정책을 바꾸지 않습니다.",
            judged.block_evidence,
            "진단 자료를 저장해 고객사 보안 담당자에게 전달해 주세요.",
            evidence=[judged.block_evidence],
            facts={"launch_crash": "blocked", "security_block": "yes"},
        )
    if judged.crash_modules:
        module = judged.crash_modules[0]
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "pc_issue",
            f"VPN 프로그램이 오류로 종료된 기록이 있습니다. 충돌 모듈: {module}.",
            module,
            "실행 중인 정상 서비스는 재시작하지 않습니다. 오류 기록을 저장해 주세요.",
            fix_action="collect_logs",
            evidence=[f"module={module}"],
            facts={"launch_crash": "crashed", "crash_module": module},
        )
    if running is False:
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "info",
            "VPN 프로세스가 실행 중이 아닙니다. 실행 직후 종료 기록은 없어 미실행만으로 오류로 보지 않습니다.",
            "process=not_running",
            facts={"launch_crash": "not_running"},
        )
    return CheckResult(
        "app_launch_crash",
        "실행 직후 종료",
        "unknown",
        "프로세스 실행 여부를 확인하지 못했습니다.",
        "process=query_failed",
        facts={"launch_crash": "unknown"},
    )


def check_leftover_install(_log: LogFn | None = None) -> CheckResult:
    by_name = {c.name: c for c in _get_components()}
    conflict = by_name.get("삭제 잔존 (Conflict.*)")
    note = conflict.note if conflict and conflict.note else "0개"
    return CheckResult(
        "leftover_install",
        "이전 설치 기록 (참고)",
        "info",
        f"Downloaded Program Files 내 Conflict.* 항목: {note} (개수만으로 오류/주의를 판정하지 않습니다).",
        f"Conflict.*={note}",
        evidence=[conflict.reason if conflict else "Conflict.* 항목 없음"],
    )


def check_admin_elevation(_log: LogFn | None = None) -> CheckResult:
    try:
        elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        elevated = False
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


def check_f5_services(_log: LogFn | None = None) -> CheckResult:
    from app.f5_components import STATUS_INSTALLED

    by_name = {c.name: c for c in _get_components()}
    fail_list: list[str] = []
    warn_list: list[str] = []
    unknown_list: list[str] = []
    ev: list[str] = []

    ci_presence = "unknown"
    ci_start = "unknown"
    ci_runtime = "unknown"
    ci = by_name.get("Component Installer")
    if ci is not None:
        state, start = _parse_service_status(ci.service_status)
        ev.append(f"F5 Networks Component Installer (필수): {ci.service_status or state}")
        if state == "MISSING":
            fail_list.append("Component Installer 미설치")
            ci_presence = "missing"
        elif state == "ERROR":
            unknown_list.append("Component Installer 확인 불가")
        elif state != "RUNNING" and start == "AUTO":
            fail_list.append(f"Component Installer {state}")
            ci_presence = "installed"
            ci_start = "auto"
            ci_runtime = "stopped" if state == "STOPPED" else "unknown"
        elif state != "RUNNING":
            warn_list.append(f"Component Installer {state}")
            ci_presence = "installed"
            ci_start = "disabled" if start == "DISABLED" else ("manual" if start == "MANUAL" else "unknown")
            ci_runtime = "stopped" if state == "STOPPED" else "unknown"
        else:
            ci_presence = "installed"
            ci_start = "auto" if start == "AUTO" else ("disabled" if start == "DISABLED" else "manual")
            ci_runtime = "running"
    else:
        unknown_list.append("Component Installer 확인 불가")

    svc_facts = {
        "service_presence": ci_presence,
        "start_type": ci_start,
        "runtime": ci_runtime,
    }

    for comp_name, svc_name in OPTIONAL_SERVICE_COMPONENTS:
        comp = by_name.get(comp_name)
        if comp is None or comp.status != STATUS_INSTALLED:
            ev.append(f"{svc_name} (선택 · {comp_name}): 미설치")
            continue
        state, start = _parse_service_status(comp.service_status)
        ev.append(f"{svc_name} (선택 · {comp_name}): {comp.service_status or state}")
        if state == "ERROR":
            unknown_list.append(f"{svc_name} 확인 불가")
        elif state != "RUNNING" and start == "AUTO":
            warn_list.append(f"{svc_name} {state}")

    tech = "; ".join(ev)
    if fail_list:
        return CheckResult(
            "f5_services",
            "F5 서비스",
            "pc_issue",
            f"필수 F5 서비스 이상: {', '.join(fail_list)}",
            tech,
            "「F5 서비스 재시작」을 실행해 보세요. 미설치 상태라면 삭제 후 재설치가 필요합니다.",
            fix_action="restart_f5_services",
            evidence=ev,
            facts=svc_facts,
        )
    if warn_list:
        return CheckResult(
            "f5_services",
            "F5 서비스",
            "suspect",
            f"일부 설치된 F5 서비스가 실행 중이 아닙니다: {', '.join(warn_list)}",
            tech,
            "「F5 서비스 재시작」으로 서비스를 다시 시작해 보세요.",
            fix_action="restart_f5_services",
            evidence=ev,
            facts=svc_facts,
        )
    if unknown_list:
        return CheckResult(
            "f5_services",
            "F5 서비스",
            "unknown",
            f"일부 F5 서비스 상태를 확인할 수 없습니다: {', '.join(unknown_list)}",
            tech,
            evidence=ev,
            facts=svc_facts,
        )
    return CheckResult(
        "f5_services",
        "F5 서비스",
        "ok",
        "설치된 F5 서비스가 정상 실행 중입니다.",
        tech,
        evidence=ev,
        facts=svc_facts,
    )


def check_os_vpn_services(_log: LogFn | None = None) -> CheckResult:
    """Check Windows OS VPN services using the exact same classifier as Home health check."""
    missing: list[str] = []
    disabled: list[str] = []
    stopped_auto: list[str] = []
    pending: list[str] = []
    stopped_manual: list[str] = []
    unknowns: list[str] = []
    ev: list[str] = []
    for name in OS_VPN_SERVICES:
        status, start = _service_info(name)
        verdict = classify_os_vpn_service(status, start)
        ev.append(f"{name}: {status}" + (f" (시작유형: {start})" if start else ""))
        if verdict == "missing":
            missing.append(name)
        elif verdict == "disabled":
            disabled.append(name)
        elif verdict == "stopped_auto":
            stopped_auto.append(name)
        elif verdict == "pending":
            pending.append(f"{name}({status})")
        elif verdict == "idle_manual":
            stopped_manual.append(name)
        elif verdict == "unknown":
            unknowns.append(f"{name}({status}/{start or '?'})")
    tech = "; ".join(ev)
    if missing:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "pc_issue",
            f"VPN 연결에 필요한 Windows 서비스가 없습니다: {', '.join(missing)}",
            tech,
            "시스템 파일 검사(SFC) 또는 관리자 점검이 필요합니다.",
            fix_action="run_sfc",
            evidence=ev,
            facts={"service_presence": "missing", "start_type": "unknown", "runtime": "unknown"},
        )
    if disabled:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "pc_issue",
            f"Windows VPN 서비스가 비활성화(DISABLED)되어 있습니다: {', '.join(disabled)}",
            tech,
            "서비스 관리자(services.msc)에서 시작 유형을 수동/자동으로 변경한 뒤 시작해야 합니다.",
            evidence=ev,
            facts={"service_presence": "installed", "start_type": "disabled", "runtime": "stopped"},
        )
    if stopped_auto:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "pc_issue",
            f"자동 시작 Windows VPN 서비스가 중지되어 있습니다: {', '.join(stopped_auto)}",
            tech,
            "「Windows VPN 서비스 재시작」을 실행하여 서비스를 시작하세요.",
            fix_action="restart_vpn_services",
            evidence=ev,
            facts={"service_presence": "installed", "start_type": "auto", "runtime": "stopped"},
        )
    if pending:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "suspect",
            f"Windows VPN 서비스가 전환/일시중지 상태입니다: {', '.join(pending)}",
            tech,
            "잠시 후 다시 진단하거나 상태가 지속되면 PC 재부팅 후 확인하세요.",
            evidence=ev,
            facts={"service_presence": "installed", "start_type": "unknown", "runtime": "pending"},
        )
    if unknowns:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "unknown",
            f"Windows VPN 서비스 상태 또는 시작 유형을 확인할 수 없습니다: {', '.join(unknowns)}",
            tech,
            evidence=ev,
            facts={"service_presence": "unknown", "start_type": "unknown", "runtime": "unknown"},
        )
    if stopped_manual:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "ok",
            f"수동 시작(MANUAL) 서비스가 대기 중지 상태입니다({', '.join(stopped_manual)}). "
            "VPN 미연결 상태에서는 정상일 수 있습니다.",
            tech,
            evidence=ev,
            facts={"service_presence": "installed", "start_type": "manual", "runtime": "stopped"},
        )
    return CheckResult(
        "os_vpn_services",
        "Windows VPN 서비스",
        "ok",
        "Windows VPN 지원 서비스가 실행 중입니다.",
        tech,
        evidence=ev,
        facts={"service_presence": "installed", "start_type": "auto", "runtime": "running"},
    )


def check_vpn_adapter(_log: LogFn | None = None) -> CheckResult:
    ok, status = _vpn_adapter_ok()
    tech = f"{VPN_ADAPTER_NAME}={status}"
    ev = [f"{VPN_ADAPTER_NAME}: {status}"]
    if ok and "disconnected" in status.lower():
        from app.vpn_monitor import probe_vpn_tunnel_state

        tunnel, tunnel_ev = probe_vpn_tunnel_state()
        ev.extend(tunnel_ev)
        if tunnel == "connected":
            return CheckResult(
                "vpn_adapter",
                "VPN 어댑터 설치",
                "info",
                "RAS/PPP 터널은 연결된 상태인데 F5 어댑터가 Disconnected로 표시됩니다. "
                "이 표시만으로 어댑터 손상이나 재설치 대상으로 보지 않습니다.",
                tech + f", tunnel={tunnel}",
                evidence=ev,
                facts={"adapter_state": "present", "link_display": "disconnected_while_tunnel"},
            )
        return CheckResult(
            "vpn_adapter",
            "VPN 어댑터 설치",
            "info",
            "F5 어댑터 드라이버는 있으나 연결 상태가 Disconnected입니다. "
            "드라이버가 없는 상태와 다르며, 이 표시만으로 삭제하거나 재설치하지 않습니다.",
            tech + f", tunnel={tunnel}",
            evidence=ev,
            facts={"adapter_state": "present", "link_display": "disconnected"},
        )
    if ok:
        return CheckResult(
            "vpn_adapter",
            "VPN 어댑터 설치",
            "ok",
            "VPN 어댑터(드라이버)가 설치되어 있습니다. 설치만으로 터널 연결 정상은 아닙니다.",
            tech,
            evidence=ev,
            facts={"adapter_state": "present"},
        )
    if status.startswith("확인 실패"):
        return CheckResult(
            "vpn_adapter",
            "VPN 어댑터 설치",
            "unknown",
            f"VPN 어댑터 설치 상태를 확인할 수 없습니다. ({status})",
            tech,
            evidence=ev,
            facts={"adapter_state": "unknown"},
        )
    return CheckResult(
        "vpn_adapter",
        "VPN 어댑터 설치",
        "pc_issue",
        "F5 Networks VPN Adapter가 없거나 비정상입니다.",
        tech,
        "F5 VPN 어댑터 이상은 WAN Miniport 삭제 대상이 아닙니다. 「Edge Client 삭제 후 재설치」를 검토해 주세요.",
        fix_action="reinstall_edge_client",
        evidence=ev,
        facts={"adapter_state": "missing"},
    )


def check_internet_basic(_log: LogFn | None = None) -> CheckResult:
    code, out = _run(["ping", "-n", "2", "-w", "2000", "8.8.8.8"], timeout=10)
    ok = code == 0 and ("TTL=" in out or "ttl=" in out)
    tech = out.strip().splitlines()[-1] if out.strip() else f"code={code}"
    if ok:
        return CheckResult(
            "internet_basic",
            "외부 ICMP 응답 (8.8.8.8)",
            "ok",
            "기본 외부 통신(ICMP) 응답이 확인되었습니다. ICMP만으로 인터넷 접속 가능을 단정하지는 않습니다.",
            tech,
            evidence=[tech],
            facts={"icmp": "ok"},
        )
    return CheckResult(
        "internet_basic",
        "외부 ICMP 응답 (8.8.8.8)",
        "suspect",
        "외부 ICMP(8.8.8.8) 응답이 없습니다. Ping 실패만으로 접속 불가나 PC 네트워크 장애로 보지 않습니다.",
        tech,
        "TCP·HTTPS 결과를 함께 보세요. ICMP 실패만으로 네트워크 초기화나 라우팅 변경을 하지 않습니다.",
        evidence=[tech],
        facts={"icmp": "fail", "icmp_only": "yes"},
    )


def check_proxy_settings(_log: LogFn | None = None) -> CheckResult:
    import winreg

    enabled = False
    server = ""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                enabled = bool(winreg.QueryValueEx(key, "ProxyEnable")[0])
            except OSError:
                pass
            try:
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except OSError:
                pass
    except OSError as exc:
        return CheckResult(
            "proxy_settings",
            "프록시 설정",
            "suspect",
            "프록시 설정을 확인하지 못했습니다.",
            str(exc),
        )
    tech = f"ProxyEnable={enabled}, ProxyServer={server or '(none)'}"
    code, winhttp = _run(["netsh", "winhttp", "show", "proxy"], timeout=8)
    tech += f" | winhttp: {winhttp.strip()[:120]}"
    if enabled and server:
        return CheckResult(
            "proxy_settings",
            "프록시 설정",
            "info",
            "사용자 프록시가 켜져 있습니다. 회사 정책상 정상일 수 있으며, 그 자체로 VPN 장애로 단정하지 않습니다.",
            tech,
            "VPN 접속 안내에 따라 프록시 예외가 필요한지 담당자에게 확인해 주세요. 임의로 끄지 마세요.",
        )
    return CheckResult(
        "proxy_settings",
        "프록시 설정",
        "ok",
        "사용자 프록시는 꺼져 있거나 비어 있습니다.",
        tech,
    )


def _route_snapshot(dest_ip: str = "") -> tuple[str, str, str, bool, bool, str]:
    """Return (mode, dest_path, tech, query_failed, leftover_confirmed, tunnel_state)."""
    from app.route_judge import judge_routes
    from app.vpn_tunnel_detect import probe_f5_tunnel

    try:
        probe = probe_f5_tunnel()
        tunnel = probe.state
        tunnel_ip = probe.adapter_ip or ""
    except Exception:  # noqa: BLE001
        tunnel = "unknown"
        tunnel_ip = ""
    connected = None
    if tunnel == "connected":
        connected = True
    elif tunnel == "disconnected":
        connected = False
    judgment = judge_routes(dest_ip=dest_ip, tunnel_connected=connected, tunnel_ip=tunnel_ip)
    return (
        judgment.mode,
        judgment.dest_path,
        judgment.tech,
        judgment.query_failed,
        judgment.leftover_confirmed,
        tunnel,
    )


def check_routing_default(_log: LogFn | None = None) -> CheckResult:
    mode, _path, tech, failed, leftover_confirmed, tunnel = _route_snapshot()
    if failed or mode == "unknown":
        return CheckResult(
            "routing_default",
            "기본 경로",
            "unknown",
            "기본 경로를 조회하지 못했습니다. 조회 실패와 경로 없음은 구분하며, 조회 실패만으로 경로를 삭제하거나 네트워크를 초기화하지 않습니다.",
            tech,
            facts={"route_state": "unknown", "query_failed": "yes"},
        )
    if mode == "missing":
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "기본 경로가 보이지 않습니다. 원인 확인 전에 라우팅을 삭제하지 않습니다.",
            tech,
            facts={"route_state": "missing", "tunnel_mode": "missing", "tunnel_state": tunnel},
        )
    if mode == "leftover" or (leftover_confirmed and tunnel == "disconnected"):
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "연결 전 스냅샷과 비교했을 때 VPN 종료 후에도 VPN 경로가 남아 있습니다. "
            "고객사 정책으로 유지된 설정과 구분되지 않으면 경로를 삭제하지 않습니다.",
            tech,
            facts={"route_state": "leftover", "tunnel_mode": "full", "tunnel_state": tunnel},
        )
    if tunnel == "disconnected" and mode in ("full", "split") and "vpn_ips=" in tech and "vpn_ips=[]" not in tech:
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "터널은 끊긴 상태로 보이지만 VPN 인터페이스 IP가 경로에 있습니다. "
            "연결 전후 비교 자료가 없어 잔존으로 확정하지 않으며, 경로를 임의로 삭제하지 않습니다.",
            tech,
            facts={"route_state": "possible_residual", "tunnel_mode": mode, "tunnel_state": tunnel},
        )
    if mode == "full":
        return CheckResult(
            "routing_default",
            "기본 경로",
            "info",
            "VPN 터널 인터페이스로 향하는 Full Tunnel 형태 경로가 보입니다. "
            "이 경로만으로 네트워크 오류나 고객사 인터넷 정책을 확정하지 않으며, 정상 설정을 바꾸지 않습니다.",
            tech,
            facts={"route_state": "present", "tunnel_mode": "full", "tunnel_state": tunnel},
        )
    label = "Split Tunnel" if mode == "split" else "기존 네트워크"
    return CheckResult(
        "routing_default",
        "기본 경로",
        "ok",
        f"기본 경로가 확인되었습니다. 현재 구분은 {label} 입니다. 정상 설정은 변경하지 않습니다.",
        tech,
        facts={"route_state": "present", "tunnel_mode": mode, "tunnel_state": tunnel},
    )


def check_vpn_fqdn_config(_log: LogFn | None = None) -> CheckResult:
    from app.resolve import resolve_vpn_fqdn

    host, source = resolve_vpn_fqdn()
    if host:
        src = "사용자 정보에 입력한 도메인" if source == "user_info" else "설정 파일"
        return CheckResult(
            "vpn_fqdn_config",
            "VPN 주소",
            "ok",
            f"점검에 사용할 VPN 주소: {host} ({src})",
            f"{host} via {source}",
        )
    return CheckResult(
        "vpn_fqdn_config",
        "VPN 주소",
        "skip",
        "VPN 접속 도메인이 없습니다. 「사용자 정보」에 도메인을 입력하면 서버 접근을 점검합니다.",
        "user_info.vpn_domain / config.vpn_fqdn empty",
        "사용자 정보에서 VPN 접속 도메인을 저장한 뒤 다시 점검해 주세요.",
        blocks_followup=True,
        facts={"skip_reason": "input_missing"},
    )


def check_dns_vpn(_log: LogFn | None = None) -> CheckResult:
    from app.resolve import resolve_vpn_fqdn

    host, _src = resolve_vpn_fqdn()
    if not host:
        return CheckResult(
            "dns_vpn",
            "VPN 주소 이름 조회",
            "skip",
            "VPN 주소가 없어 이름 조회를 건너뛰었습니다.",
            "",
            blocks_followup=True,
            facts={"skip_reason": "input_missing"},
        )
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        ips = sorted({i[4][0] for i in infos})
        return CheckResult(
            "dns_vpn",
            "VPN 주소 이름 조회",
            "ok",
            f"VPN 서버 이름 조회에 성공했습니다. ({host})",
            f"{host} -> {', '.join(ips[:3])}",
        )
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "dns_vpn",
            "VPN 주소 이름 조회",
            "suspect",
            f"VPN 서버 이름({host}) 조회에 실패했습니다. (도메인 오입력, 사내/외부 DNS 서버 또는 방화벽 원인일 수 있으며 PC DNS 손상으로 단정하지 않습니다.)",
            str(exc),
            "이름 조회 실패만으로 PC DNS 캐시 손상을 확정하지 않습니다. "
            "네트워크 초기화는 하지 않습니다. 주소와 DNS 서버를 확인한 뒤, "
            "캐시 초기화는 연결을 끊지 않는 낮은 위험의 시도로만 검토합니다.",
            blocks_followup=True,
            evidence=[f"{host}: 이름 조회 실패"],
            facts={"dns_cause": "lookup_failed", "cache_corrupt": "no"},
        )


def _tls_cause(text: str) -> str:
    low = (text or "").lower()
    if any(token in low for token in ("inspection", "intercept", "untrusted proxy", "ssl inspection")):
        return "inspection"
    if "hostname" in low or "mismatch" in low:
        return "hostname"
    return "verify_failed"


def _server_tls_detail(cause: str) -> str:
    if cause == "inspection":
        return (
            "VPN 서버 TLS 협상 중 프록시 또는 SSL Inspection 흔적이 있습니다. "
            "Edge Client 코드 서명 인증서 문제가 아니며, 인증서를 설치하거나 보안 프로그램을 끄지 않습니다."
        )
    if cause == "hostname":
        return (
            "VPN 서버 인증서의 이름이 접속 주소와 다릅니다. "
            "Edge Client 코드 서명 인증서를 설치하거나 클라이언트를 재설치하지 않습니다."
        )
    return (
        "VPN 서버 TLS 인증서 검증에 실패했습니다. "
        "이것은 서버 인증서 문제이며 Edge Client 코드 서명 인증서 문제가 아닙니다."
    )


def _ssl_inside(exc: BaseException) -> ssl.SSLError | None:
    reason = getattr(exc, "reason", None)
    if isinstance(reason, ssl.SSLError):
        return reason
    if isinstance(exc, ssl.SSLError):
        return exc
    return None


def _https_tls_result(detail: str) -> CheckResult:
    cause = _tls_cause(detail)
    return CheckResult(
        "https_vpn",
        "VPN 서버 HTTPS 응답",
        "suspect",
        _server_tls_detail(cause),
        f"tls_cause={cause}",
        "기술지원 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요.",
        facts={"https_stage": "tls", "tls_cause": cause, "cert_scope": "server_tls"},
    )


def _https_connect_result(exc: BaseException) -> CheckResult:
    return CheckResult(
        "https_vpn",
        "VPN 서버 HTTPS 응답",
        "suspect",
        "VPN 서버 HTTPS 응답을 받지 못했습니다. DNS·TCP·TLS와 구분해 연결 단계의 실패로 봅니다.",
        type(exc).__name__,
        "입력한 VPN 주소와 네트워크 상태를 확인하세요. 계속되면 담당자에게 문의해 주세요.",
        blocks_followup=False,
        facts={"https_stage": "connect"},
    )


def check_https_vpn(_log: LogFn | None = None) -> CheckResult:
    from urllib.error import HTTPError, URLError

    from app.resolve import resolve_vpn_fqdn

    host, _src = resolve_vpn_fqdn()
    if not host:
        return CheckResult(
            "https_vpn",
            "VPN 서버 보안 연결",
            "skip",
            "VPN 주소가 없어 HTTPS 점검을 건너뛰었습니다.",
            "",
            facts={"skip_reason": "input_missing"},
        )
    url = f"https://{host}/"
    try:
        ctx = ssl.create_default_context()
        req = Request(url, method="GET")
        with urlopen(req, timeout=10, context=ctx) as resp:  # noqa: S310
            code = int(getattr(resp, "status", 200) or 200)
            final = str(getattr(resp, "geturl", lambda: url)() or url)
    except HTTPError as exc:
        code = int(exc.code)
        return CheckResult(
            "https_vpn",
            "VPN 서버 HTTPS 응답",
            "info",
            f"VPN 서버가 HTTP {code}로 응답했습니다. 서버까지 연결되었고, 네트워크 연결 실패가 아닙니다.",
            f"GET {url} -> HTTP {code}",
            "응답 코드와 접속 방식을 기술지원 자료에 포함해 담당자에게 전달해 주세요. "
            "네트워크 초기화나 재설치는 하지 않습니다.",
            facts={"https_stage": "http_status", "http_code": str(code), "cert_scope": "server_tls"},
        )
    except URLError as exc:
        ssl_exc = _ssl_inside(exc)
        if ssl_exc is not None:
            return _https_tls_result(str(ssl_exc))
        return _https_connect_result(exc)
    except ssl.SSLError as exc:
        return _https_tls_result(str(exc))
    except (TimeoutError, OSError) as exc:
        return _https_connect_result(exc)
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "https_vpn",
            "VPN 서버 HTTPS 응답",
            "unknown",
            "HTTPS 응답 단계를 확인하지 못했습니다. 연결 실패로 단정하지 않습니다.",
            type(exc).__name__,
            facts={"https_stage": "unknown"},
        )
    if code in (301, 302, 303, 307, 308) or final.rstrip("/") != url.rstrip("/"):
        from app.user_info import redact_redirect_url

        safe_final = redact_redirect_url(final)
        return CheckResult(
            "https_vpn",
            "VPN 서버 HTTPS 응답",
            "info",
            f"VPN 서버가 HTTP {code} 리다이렉션으로 응답했습니다. 네트워크 연결 실패가 아닙니다.",
            f"GET {url} -> {safe_final} ({code})",
            facts={"https_stage": "redirect", "http_code": str(code)},
        )
    if 200 <= code < 400:
        return CheckResult(
            "https_vpn",
            "VPN 서버 보안 연결",
            "ok",
            "VPN 서버와의 보안 연결(HTTPS)이 가능합니다.",
            f"GET {url} -> {code}",
            facts={"https_stage": "http", "http_code": str(code)},
        )
    return CheckResult(
        "https_vpn",
        "VPN 서버 HTTPS 응답",
        "info",
        f"VPN 서버가 HTTP {code}로 응답했습니다. 서버까지 연결되었고, 네트워크 연결 실패가 아닙니다.",
        f"GET {url} -> HTTP {code}",
        facts={"https_stage": "http_status", "http_code": str(code)},
    )


def check_dns_public(_log: LogFn | None = None) -> CheckResult:
    host = "www.microsoft.com"
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        ips = sorted({i[4][0] for i in infos})
        return CheckResult(
            "dns_public",
            "인터넷 이름 조회",
            "ok",
            "인터넷 주소 조회가 정상입니다.",
            f"{host} -> {', '.join(ips[:3])}",
        )
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "dns_public",
            "인터넷 이름 조회",
            "suspect",
            "외부 도메인 이름 조회에 실패했습니다. 사내 DNS 정책·네트워크 차단일 수 있으며 PC DNS 설정 손상으로 단정하지 않습니다.",
            str(exc),
            "DNS 캐시 초기화는 낮은 위험의 시도일 뿐이며, DNS 서버를 바꾸거나 네트워크를 초기화하지 않습니다.",
            evidence=[f"{host}: {exc}"],
            facts={"dns_cause": "lookup_failed", "cache_corrupt": "no"},
        )


def _user_target() -> tuple[str, int, bool, bool]:
    """Return (host, port, do_https, unknown_flag)."""
    from app.diag_context import get_diag_context

    ctx = get_diag_context()
    return ctx.internal_host, ctx.internal_port, ctx.internal_do_https, ctx.internal_target_unknown


def check_internal_target_user(_log: LogFn | None = None) -> CheckResult:
    host, port, _https, unknown = _user_target()
    from app.diag_context import get_diag_context

    ctx = get_diag_context()
    if host:
        return CheckResult(
            "internal_target_user",
            "업무 시스템 주소",
            "ok",
            f"입력한 점검 대상: {host}:{port}",
            ctx.internal_target or f"{host}:{port}",
        )
    # Empty / unknown — not an input failure; destination simply not verified
    detail = (
        "업무 시스템 주소를 입력하지 않아 목적지 DNS, 경로 선택, TCP, HTTPS는 확인하지 않았습니다. "
        "확인하지 못한 범위를 정상으로 보지 않습니다."
    )
    return CheckResult(
        "internal_target_user",
        "업무 시스템 주소",
        "skip",
        detail,
        "no target entered" if not unknown else "user left blank / unknown",
        "주소를 입력한 뒤 다시 점검하면 목적지 통신을 확인할 수 있습니다.",
        blocks_followup=True,
        facts={"skip_reason": "optional"},
    )


def check_internal_target_config(_log: LogFn | None = None) -> CheckResult:
    return check_internal_target_user(_log)


def check_dns_user_target(_log: LogFn | None = None) -> CheckResult:
    host, port, _https, _unk = _user_target()
    if not host:
        return CheckResult(
            "dns_user_target",
            "업무 시스템 이름 조회",
            "skip",
            "대상 주소가 없어 사내 DNS는 확인하지 않았습니다.",
            "",
            blocks_followup=True,
            facts={"skip_reason": "optional", "scope_unchecked": "dns"},
        )
    from app.dest_test import is_ip_literal, test_destination

    if is_ip_literal(host):
        return CheckResult(
            "dns_user_target",
            "업무 시스템 이름 조회",
            "ok",
            "IP 주소가 직접 입력되어 이름 조회는 해당 없습니다.",
            host,
        )
    result = test_destination(host, port, do_https=False, log=_log)
    if result.dns_ok:
        return CheckResult(
            "dns_user_target",
            "업무 시스템 이름 조회",
            "ok",
            f"이름 조회에 성공했습니다. ({host})",
            result.dns_detail,
            evidence=[result.dns_detail],
        )
    return CheckResult(
        "dns_user_target",
        "업무 시스템 이름 조회",
        "suspect",
        f"이름 조회에 실패했습니다. ({host}) 사내 DNS 또는 VPN DNS 문제일 수 있습니다.",
        result.dns_detail,
        "DNS 캐시 초기화는 연결을 끊지 않는 안전한 시도입니다. DNS 서버를 바꾸거나 네트워크를 초기화하지 마세요.",
        blocks_followup=True,
        evidence=[result.dns_detail],
        facts={"dns_cause": "lookup_failed", "cache_corrupt": "no", "access_stage": "dns"},
    )


def check_tcp_user_target(_log: LogFn | None = None) -> CheckResult:
    host, port, _https, _unk = _user_target()
    if not host:
        return CheckResult(
            "tcp_user_target",
            "업무 시스템 TCP 연결",
            "skip",
            "대상 주소가 없어 TCP와 목적지 경로는 확인하지 않았습니다.",
            "",
            facts={"skip_reason": "optional", "scope_unchecked": "tcp"},
        )
    from app.dest_test import test_destination

    result = test_destination(host, port, do_https=False, log=_log)
    dest_ip = ""
    if result.resolved_ips:
        dest_ip = result.resolved_ips[0]
    elif result.dns_ok:
        try:
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
            dest_ip = sorted({i[4][0] for i in infos})[0]
        except Exception:  # noqa: BLE001
            dest_ip = ""
    _mode, path, path_tech, _failed, _leftover, _tunnel = _route_snapshot(dest_ip)
    path_note = {
        "tunnel": "목적지 경로는 VPN 터널 인터페이스입니다.",
        "physical": "목적지 경로는 기존 물리 네트워크 인터페이스입니다. Split Tunnel에서 사내 경로가 빠졌을 수 있습니다.",
        "missing": "목적지 IP에 대한 경로가 보이지 않습니다.",
    }.get(path, "목적지 인터페이스는 확인하지 못했습니다.")
    if result.tcp_ok:
        return CheckResult(
            "tcp_user_target",
            "업무 시스템 TCP 연결",
            "ok",
            f"TCP 연결에 성공했습니다. ({host}:{port}) {path_note} ICMP 응답이 없어도 접속 불가로 보지 않습니다.",
            f"{result.tcp_detail}\n{path_tech}",
            evidence=[result.tcp_detail, path_note],
            facts={"path": path or "unknown", "path_ok": "yes"},
        )
    facts = {"access_stage": "tcp", "path": path or "unknown"}
    if path in ("missing", "physical") and _mode in ("split", "full"):
        facts["route_gap"] = "missing" if path == "missing" else "physical"
    return CheckResult(
        "tcp_user_target",
        "업무 시스템 TCP 연결",
        "suspect",
        f"TCP 연결에 실패했습니다. ({host}:{port}) {path_note} "
        "ACL·방화벽·서버 상태일 수 있으며 PC 단독 문제로 단정하지 않습니다. "
        "Ping 실패만으로 이 결과를 만들지 않습니다.",
        result.tcp_detail,
        "경로를 임의로 추가하거나 삭제하지 않습니다. 기술지원 자료를 담당자에게 전달해 주세요.",
        evidence=[result.tcp_detail, path_note],
        facts=facts,
    )


def check_https_user_target(_log: LogFn | None = None) -> CheckResult:
    host, port, do_https, _unk = _user_target()
    label = "업무 시스템 서비스 응답"
    if not host:
        return CheckResult(
            "https_user_target",
            label,
            "skip",
            "대상 주소가 없어 서비스 응답은 확인하지 않았습니다.",
            "",
            facts={"skip_reason": "optional", "scope_unchecked": "https"},
        )
    if do_https:
        protocol = "https"
    elif port == 80:
        protocol = "http"
    else:
        return CheckResult(
            "https_user_target",
            label,
            "info",
            f"포트 {port}는 HTTP·HTTPS 응답 검사 대상이 아니므로 TCP 결과만 참고합니다.",
            f"{host}:{port}",
        )
    from app.dest_test import test_destination

    result = test_destination(host, port, protocol=protocol, log=_log)
    app_ok = result.https_ok if protocol == "https" else result.http_ok
    app_detail = result.https_detail if protocol == "https" else result.http_detail
    if app_ok:
        return CheckResult(
            "https_user_target",
            label,
            "ok",
            f"서비스 응답을 확인했습니다. ({app_detail}) Ping 결과와는 별개입니다.",
            app_detail or "",
            evidence=[app_detail or "", result.tls_detail or ""],
            facts={"public_stage": protocol, "https_stage": "response"},
        )
    if not result.tcp_ok:
        return CheckResult(
            "https_user_target",
            label,
            "suspect",
            "서버 연결(TCP) 전이어서 서비스 응답은 확인하지 않았습니다. Ping만으로 접속 불가로 보지 않습니다.",
            result.tcp_detail,
            facts={"access_stage": "tcp"},
        )
    if protocol == "https" and result.tls_ok is False and "실행 안 함" not in (result.tls_detail or ""):
        return CheckResult(
            "https_user_target",
            label,
            "suspect",
            "보안 연결(TLS) 확인에 실패했습니다. 서버 인증서나 중간 장비 문제일 수 있습니다. PC 문제로만 보지 마세요.",
            result.tls_detail,
            "담당자에게 확인해 주세요.",
            evidence=[result.tls_detail],
            facts={"access_stage": "tls"},
        )
    stage = "https" if protocol == "https" else "http"
    return CheckResult(
        "https_user_target",
        label,
        "suspect",
        "네트워크 연결 뒤 서비스 응답을 확인하지 못했습니다. 서버·권한 문제일 수 있으며 Ping 결과와는 별개입니다.",
        app_detail or result.tcp_detail,
        "기술지원 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요.",
        evidence=[app_detail or result.tcp_detail],
        facts={"access_stage": stage, "https_stage": stage},
    )


def check_dns_internal(_log: LogFn | None = None) -> CheckResult:
    r = check_dns_user_target(_log)
    return CheckResult(
        "dns_internal",
        r.user_label,
        r.status,
        r.user_detail,
        r.tech_detail,
        r.fix_hint,
        r.fix_action,
        r.blocks_followup,
        r.evidence,
    )


def check_https_internal(_log: LogFn | None = None) -> CheckResult:
    r = check_https_user_target(_log)
    return CheckResult(
        "https_internal",
        r.user_label,
        r.status,
        r.user_detail,
        r.tech_detail,
        r.fix_hint,
        r.fix_action,
        r.blocks_followup,
        r.evidence,
    )


def check_auth_failure_hint(_log: LogFn | None = None) -> CheckResult:
    return check_auth_policy_guidance(_log)


def _redact_secrets(text: str) -> str:
    kept: list[str] = []
    for line in (text or "").splitlines():
        low = line.lower()
        if any(token in low for token in ("password=", "passwd=", "otp=", "pin=", "secret=")):
            continue
        kept.append(line)
    return "\n".join(kept)


def read_client_log_excerpt() -> str:
    """Read a short tail of known F5 client logs. Secret assignments are dropped."""
    import os

    names = {"f5vpn.log", "apm.log", "edgeclient.log", "vpn.log"}
    roots: list[Path] = []
    for key in ("LOCALAPPDATA", "PROGRAMDATA"):
        base = os.environ.get(key, "")
        if base:
            roots.append(Path(base) / "F5 Networks")
    chunks: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        files: list[Path] = []
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_file() and entry.name.lower() in names:
                    files.append(entry)
                elif entry.is_dir():
                    for child in entry.iterdir():
                        if child.is_file() and child.name.lower() in names:
                            files.append(child)
            except OSError:
                continue
        for path in files[:4]:
            try:
                chunks.append(path.read_text(encoding="utf-8", errors="replace")[-4000:])
            except OSError:
                continue
    return _redact_secrets("\n".join(chunks)[-8000:])


def _failure_phrase(text: str) -> bool:
    raw = text or ""
    low = raw.lower()
    markers = (
        "실패",
        "틀렸",
        "올바르지",
        "거부",
        "denied",
        "failed",
        "invalid",
        "incorrect",
        "rejected",
        "locked",
        "허용되지",
        "오류",
        "error",
        "잠겼",
        "잠금",
        "끊",
        "disconnect",
        "timeout",
    )
    return any(token in low or token in raw for token in markers)


def _line_matches_issue(line: str) -> bool:
    """True only when this same line carries a time near the known issue time."""
    from datetime import datetime

    from app.install_diagnostics import _near, current_issue_time

    issue = current_issue_time()
    if issue is None or not (line or "").strip():
        return False
    import re

    match = re.search(r"(20\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2})", line)
    if not match:
        return False
    raw = match.group(1).replace("T", " ")
    local_tz = datetime.now().astimezone().tzinfo
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M").replace(tzinfo=local_tz)
    except ValueError:
        return False
    return _near(when, issue)


def _client_log_relation(excerpt: str) -> str:
    """Return none, unknown, unrelated, or related. Time and the error share one line."""
    if not (excerpt or "").strip():
        return "none"
    from app.install_diagnostics import current_issue_time

    if current_issue_time() is None:
        return "unknown"
    saw_problem = False
    for line in excerpt.splitlines():
        low = line.lower()
        problem = _failure_phrase(line) and any(
            token in low or token in line
            for token in ("초기화", "initialization", "tunnel", "터널")
        )
        if not problem:
            continue
        saw_problem = True
        if _line_matches_issue(line):
            return "related"
    return "unrelated" if saw_problem else "unrelated"


def _auth_category(text: str) -> str:
    """Classify one record. A keyword without a failure phrase is not an auth error."""
    raw = text or ""
    if not _failure_phrase(raw):
        return ""
    low = raw.lower()
    rules = (
        (("otp", "one-time", "일회용", "mfa", "인증번호", "인증 코드"), "otp"),
        (("saml", "sso", "단일 로그인"), "saml"),
        (("계정 잠", "잠겼", "account lock", "locked out", "계정 제한", "비활성화된 계정"), "account"),
        (("endpoint inspection", "보안 검사", "access policy", "정책에 의해", "허용되지 않"), "policy"),
        (("비밀번호", "password", "credential", "자격 증명", "아이디", "사용자 이름"), "credential"),
    )
    for keys, kind in rules:
        if any(key in low or key in raw for key in keys):
            return kind
    return ""


def _auth_from_logs(excerpt: str) -> str:
    """Auth failure only when the keyword, the failure, and the time are on one line."""
    for line in (excerpt or "").splitlines():
        kind = _auth_category(line)
        if kind and _line_matches_issue(line):
            return kind
    return ""


def _disconnect_from_logs(excerpt: str) -> str:
    """physical, session, or tunnel — only from the line that also has the issue time."""
    for line in (excerpt or "").splitlines():
        if not _line_matches_issue(line):
            continue
        low = line.lower()
        if any(token in low or token in line for token in ("link down", "media disconnect", "물리", "cable unplugged")):
            return "physical"
        if any(
            token in low or token in line
            for token in ("idle timeout", "session limit", "유휴", "세션 제한", "server closed", "세션이 종료")
        ):
            return "session"
        if _failure_phrase(line) and any(
            token in low or token in line for token in ("tunnel", "터널", "ras disconnected", "vpn disconnected")
        ):
            return "tunnel"
    return ""


_AUTH_GUIDE = {
    "otp": "OTP 또는 MFA 실패로 보입니다. PC 설정 문제가 아니며, 비밀번호와 OTP 값은 수집하지 않습니다.",
    "saml": "SAML 또는 SSO 인증 문제로 보입니다. PC 복구로 고객사 인증 정책을 바꾸지 않습니다.",
    "account": "계정 잠금·제한·비활성으로 보입니다. PC에서 계정 정책을 해제하지 않습니다.",
    "policy": "APM 또는 Endpoint Inspection 정책에 의한 접속 제한으로 보입니다. PC 장애로 단정하지 않습니다.",
    "credential": "아이디 또는 비밀번호 오류로 보입니다. 비밀번호는 수집하지 않으며 PC 재설치로 해결하지 않습니다.",
}


def check_auth_policy_guidance(_log: LogFn | None = None) -> CheckResult:
    from app.user_info import get_user_info

    kind = _auth_category(get_user_info().error_text or "")
    if not kind:
        kind = _auth_from_logs(read_client_log_excerpt())
    if kind:
        return CheckResult(
            "auth_policy_guidance",
            "인증 정책 안내",
            "needs_admin",
            _AUTH_GUIDE[kind],
            f"auth_cause={kind}",
            "오류 문구의 종류만 기록했습니다. 비밀번호나 OTP를 입력하지 말고 "
            "기술지원 자료를 담당자에게 전달해 주세요.",
            facts={"auth_cause": kind},
        )
    return CheckResult(
        "auth_policy_guidance",
        "인증 정책 안내",
        "needs_admin",
        "로그인 화면이 표시된 뒤 계정·비밀번호·OTP·SAML 등 인증이 실패하는 경우, "
        "PC에서 고객사 인증 정책 통과 여부를 판정할 수 없습니다.",
        "APM/AD/LDAP/RADIUS/SAML — guidance only",
        "오류 메시지와 기술지원 자료를 저장해 고객사 VPN 담당자에게 문의해 주세요. "
        "비밀번호나 OTP를 이 프로그램에 입력하지 마세요.",
    )


def check_endpoint_inspect_hint(_log: LogFn | None = None) -> CheckResult:
    from app.f5_components import STATUS_INSTALLED, STATUS_NOT_INSTALLED, STATUS_UNKNOWN

    by_name = {c.name: c for c in _get_components()}
    ep = by_name.get("Endpoint Security")
    op = by_name.get("OPSWAT Integration Libraries")
    ev = []
    for c in (ep, op):
        if c:
            ver = f" (v{c.version})" if c.version else ""
            ev.append(f"{c.name}: {c.status}{ver} — {c.reason}")

    if ep and ep.status == STATUS_INSTALLED and op and op.status == STATUS_INSTALLED:
        return CheckResult(
            "endpoint_inspect_hint",
            "Endpoint Security / OPSWAT (참고)",
            "info",
            "Endpoint Security 및 OPSWAT 구성 요소가 설치되어 있습니다. "
            "설치만으로 보안 검사 통과를 의미하지는 않습니다.",
            "; ".join(ev),
            "보안 검사 실패가 계속되면 실패 화면과 로그를 저장해 담당자에게 전달해 주세요. "
            "보안 프로그램을 임의로 끄지 마세요.",
            evidence=ev,
        )
    if (ep and ep.status == STATUS_UNKNOWN) or (op and op.status == STATUS_UNKNOWN):
        return CheckResult(
            "endpoint_inspect_hint",
            "Endpoint Security / OPSWAT (참고)",
            "info",
            "Endpoint Security 또는 OPSWAT 상태를 확인하지 못했습니다. 선택 구성일 수 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if (ep and ep.status == STATUS_NOT_INSTALLED) or (op and op.status == STATUS_NOT_INSTALLED):
        return CheckResult(
            "endpoint_inspect_hint",
            "Endpoint Security / OPSWAT (참고)",
            "info",
            "Endpoint Security 또는 OPSWAT가 확인되지 않습니다. 고객사 패키지에 따라 선택 구성일 수 있으며 "
            "미설치만으로 오류로 판정하지 않습니다.",
            "; ".join(ev),
            "보안 검사 실패 화면이 있다면 로그를 저장해 담당자에게 확인해 주세요.",
            evidence=ev,
        )
    return CheckResult(
        "endpoint_inspect_hint",
        "Endpoint Security / OPSWAT (참고)",
        "info",
        "Endpoint Security 구성 요소 정보를 가져오지 못했습니다.",
        "",
        evidence=ev,
    )


def check_browser_helper_hint(_log: LogFn | None = None) -> CheckResult:
    from app.diag_context import get_diag_context
    from app.f5_components import STATUS_INSTALLED, STATUS_UNKNOWN

    ctx = get_diag_context()
    # Skip as material finding unless user indicated browser path
    if ctx.access_path and ctx.access_path not in ("browser", "both"):
        return CheckResult(
            "browser_helper_hint",
            "브라우저 VPN Helper (참고)",
            "info",
            "전용 클라이언트 사용으로 선택되어 Browser Helper는 참고만 확인합니다.",
            f"access_path={ctx.access_path}",
        )

    by_name = {c.name: c for c in _get_components()}
    bh = by_name.get("Browser Helper")
    bc = by_name.get("Base Controls")
    ev = []
    for c in (bh, bc):
        if c:
            ver = f" (v{c.version})" if c.version else ""
            ev.append(f"{c.name}: {c.status}{ver} — {c.reason}")

    if bh and bh.status == STATUS_INSTALLED:
        return CheckResult(
            "browser_helper_hint",
            "브라우저 VPN Helper (참고)",
            "info",
            "Browser Helper 구성 요소가 설치되어 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if bh and bh.status == STATUS_UNKNOWN:
        return CheckResult(
            "browser_helper_hint",
            "브라우저 VPN Helper (참고)",
            "info",
            "전용 Browser Helper(F5NetworksSSO.exe)는 미확인입니다. Edge Client 단독 환경에서는 정상일 수 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if bc and bc.status == STATUS_INSTALLED:
        return CheckResult(
            "browser_helper_hint",
            "브라우저 VPN Helper (참고)",
            "info",
            "전용 Browser Helper는 없고 Base Controls는 설치되어 있습니다. 필수 구성으로 보지 않습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    return CheckResult(
        "browser_helper_hint",
        "브라우저 VPN Helper (참고)",
        "info",
        "Browser Helper가 확인되지 않습니다. 모든 환경의 필수 구성 요소는 아니며, "
        "이 사실만으로 VPN 연결 오류로 판정하지 않습니다.",
        "; ".join(ev),
        evidence=ev,
    )


def check_reconnect_hint(_log: LogFn | None = None) -> CheckResult:
    from app.vpn_monitor import probe_vpn_tunnel_state

    cause = _disconnect_from_logs(read_client_log_excerpt())
    tunnel, evidence = probe_vpn_tunnel_state()
    if cause == "physical":
        return CheckResult(
            "reconnect_hint",
            "재접속 안내 (참고)",
            "suspect",
            "장애 시각과 같은 로그에 물리 네트워크 단절이 있습니다. VPN 터널만 끊긴 것으로 보지 않으며, 정상 서비스는 재시작하지 않습니다.",
            "disconnect_cause=physical",
            "유선·Wi-Fi 연결을 확인하세요. VPN 재설치나 네트워크 초기화는 하지 않습니다.",
            evidence=evidence,
            facts={"disconnect_cause": "physical", "tunnel_state": tunnel},
        )
    if cause == "session":
        return CheckResult(
            "reconnect_hint",
            "재접속 안내 (참고)",
            "needs_admin",
            "장애 시각과 같은 로그에 세션·유휴 제한 또는 서버 종료가 있습니다. PC 장애로 단정하지 않습니다.",
            "disconnect_cause=session",
            "끊긴 시각과 기술지원 자료를 고객사 VPN 담당자에게 전달해 주세요.",
            evidence=evidence,
            facts={"disconnect_cause": "session", "session_limit": "yes", "tunnel_state": tunnel},
        )
    if cause == "tunnel":
        return CheckResult(
            "reconnect_hint",
            "재접속 안내 (참고)",
            "suspect",
            "장애 시각과 같은 로그에 VPN 터널 단절이 있습니다. 지금 상태 한 번만으로 반복 끊김의 원인을 확정하지 않습니다.",
            "disconnect_cause=tunnel",
            "재연결 기록과 기술지원 자료를 함께 전달해 주세요. 지연이나 단절 기록만으로 재설치하지 않습니다.",
            evidence=evidence,
            facts={"disconnect_cause": "tunnel", "log_related": "yes", "tunnel_state": tunnel},
        )
    return CheckResult(
        "reconnect_hint",
        "재접속 안내 (참고)",
        "info",
        f"현재 터널 상태는 {tunnel} 입니다. 단일 상태 조회만으로 반복 끊김을 확정하지 않습니다. "
        "물리 단절, 터널 단절, 세션 제한은 같은 시각의 기록이 있을 때만 구분합니다.",
        f"tunnel={tunnel}",
        evidence=evidence,
        facts={"disconnect_cause": "", "tunnel_state": tunnel},
    )


def check_update_fail_hint(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "update_fail_hint",
        "업데이트 안내 (참고)",
        "info",
        "자동 업데이트 실패는 설치 환경 검사로 판단합니다. 이 안내만으로 제품을 삭제하거나 다시 설치하지 않습니다.",
        "component mix / installer loop — reference guidance",
    )


def check_post_disconnect_net_hint(_log: LogFn | None = None) -> CheckResult:
    from app.vpn_monitor import probe_vpn_tunnel_state

    tunnel, _evidence = probe_vpn_tunnel_state()
    return CheckResult(
        "post_disconnect_net_hint",
        "VPN 종료 후 복구 안내 (참고)",
        "info",
        f"현재 터널 상태는 {tunnel} 입니다. 실제로 끊긴 뒤에 남은 VPN 경로·DNS·프록시만 문제가 될 수 있습니다. "
        "원래의 네트워크 설정과 고객사 정책은 유지하며, 근거 없이 경로를 지우거나 DNS를 바꾸거나 네트워크를 초기화하지 않습니다.",
        f"tunnel={tunnel}",
        facts={"tunnel_state": tunnel},
    )


def check_session_admin_hint(_log: LogFn | None = None) -> CheckResult:
    if _disconnect_from_logs(read_client_log_excerpt()) == "session":
        return CheckResult(
            "session_admin_hint",
            "서버 세션 종료 안내 (참고)",
            "needs_admin",
            "장애 시각과 같은 로그에 유휴 시간 제한, 세션 제한 또는 서버 종료가 있습니다. PC에서 그 정책을 해제하지 않습니다.",
            "session_limit=yes",
            "끊긴 시각과 기술지원 자료를 고객사 VPN 담당자에게 전달해 주세요.",
            facts={"session_limit": "yes"},
        )
    return CheckResult(
        "session_admin_hint",
        "서버 세션 종료 안내 (참고)",
        "info",
        "세션 제한·유휴 시간·서버 종료는 같은 시각의 기록이 있을 때만 구분합니다. 현재 상태 한 번으로 확정하지 않습니다.",
        "session evidence absent",
    )


def check_tunnel_policy_hint(_log: LogFn | None = None) -> CheckResult:
    """Deprecated for end-user flow — kept as guidance-only compat wrapper."""
    return check_policy_internet_note(_log)


def check_policy_internet_note(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "policy_internet_note",
        "회사 인터넷 정책 (참고)",
        "info",
        "고객사 정책에 따라 VPN 연결 후 외부 인터넷이 제한될 수 있습니다. "
        "정상적인 Full Tunnel도 네트워크 오류가 아니며, PC에서 인터넷 허용 정책을 바꾸지 않습니다.",
        "no config policy judgment",
        "업무에 필요한 사이트만 되는지 확인하고, 정책 문의는 고객사 VPN 담당자에게 해 주세요.",
    )


def check_slow_scope_note(_log: LogFn | None = None) -> CheckResult:
    from app.diag_context import (
        SLOW_SCOPE_CONNECT,
        SLOW_SCOPE_INTERNET,
        SLOW_SCOPE_INTERNAL,
        SLOW_SCOPE_UNKNOWN,
        get_diag_context,
    )

    scope = (get_diag_context().slow_scope or SLOW_SCOPE_UNKNOWN).strip().lower()
    scope_labels = {
        SLOW_SCOPE_CONNECT: "VPN 연결에 오래 걸림",
        SLOW_SCOPE_INTERNET: "VPN 연결 후 인터넷이 느림",
        SLOW_SCOPE_INTERNAL: "사내 업무 시스템이 느림",
        SLOW_SCOPE_UNKNOWN: "범위 미지정(잘 모르겠음)",
    }
    label = scope_labels.get(scope, scope_labels[SLOW_SCOPE_UNKNOWN])
    detail = (
        f"선택하신 속도 저하 범위: {label}. "
        "DNS, TCP 연결, HTTPS 응답 시간은 서로 다른 측정이며 전송 속도가 아닙니다. "
        "비교 기준 없이 VPN 때문에 느리다고 확정하지 않으며, 지연만으로 재설치나 네트워크 초기화를 하지 않습니다."
    )
    if scope == SLOW_SCOPE_CONNECT:
        detail = (
            f"선택하신 속도 저하 범위: {label}. "
            "연결 지연은 인터넷 속도나 사내 시스템 속도와 다릅니다. "
            "비교 기준 없이 VPN 때문에 느리다고 확정하지 않으며, 지연만으로 재설치하지 않습니다."
        )
    elif scope == SLOW_SCOPE_INTERNAL:
        detail = (
            f"선택하신 속도 저하 범위: {label}. "
            "사내 시스템 지연은 인터넷 속도나 연결 지연과 다릅니다. "
            "TCP 연결 시간과 HTTPS 응답 시간을 구분해 기록하며, 지연만으로 재설치하지 않습니다."
        )
    return CheckResult(
        "slow_scope_note",
        "속도 측정 범위 (참고)",
        "info",
        detail,
        f"slow_scope={scope}",
    )


def check_vpn_tunnel_state(_log: LogFn | None = None) -> CheckResult:
    from app.diag_context import get_diag_context
    from app.vpn_monitor import probe_vpn_tunnel_state

    state, evidence = probe_vpn_tunnel_state()
    answer = get_diag_context().vpn_link_answer
    tech = f"detected={state}, user_answer={answer or '(none)'}"
    label = "VPN 연결 상태"
    if answer and answer != "unknown" and state != "unknown":
        mapped = {"connected": "connected", "disconnected": "disconnected"}.get(answer, answer)
        if mapped and mapped != state:
            return CheckResult(
                "vpn_tunnel_state",
                label,
                "unknown",
                "프로그램이 감지한 연결과 선택하신 상태가 다릅니다. "
                "VPN 프로그램에서 연결 상태를 다시 확인한 뒤 점검을 진행해 주세요.",
                tech,
                "연결 상태를 다시 확인한 뒤 진단을 진행해 주세요.",
                evidence=evidence,
                facts={"tunnel": state, "user_answer": answer, "mismatch": "yes"},
            )
    if state == "connected":
        return CheckResult(
            "vpn_tunnel_state",
            label,
            "ok",
            "VPN이 연결된 상태로 보입니다.",
            tech,
            evidence=evidence,
            facts={"tunnel": "connected"},
        )
    if state == "disconnected":
        detail = "VPN이 연결되지 않은 것으로 보입니다."
        if answer == "connected":
            return CheckResult(
                "vpn_tunnel_state",
                label,
                "unknown",
                detail + " 선택하신 ‘연결됨’과 달라 추가 확인이 필요합니다.",
                tech,
                evidence=evidence,
                facts={"tunnel": "disconnected", "user_answer": answer, "mismatch": "yes"},
            )
        return CheckResult(
            "vpn_tunnel_state",
            label,
            "info",
            detail + " VPN 연결이 필요한 문제라면 연결한 뒤 다시 점검해 주세요.",
            tech,
            evidence=evidence,
            facts={"tunnel": "disconnected"},
        )
    if answer == "connected":
        return CheckResult(
            "vpn_tunnel_state",
            label,
            "info",
            "연결 여부를 자동으로 확인하지 못했습니다. 선택하신 ‘연결됨’을 참고합니다.",
            tech,
            evidence=evidence,
            facts={"tunnel": "unknown", "user_answer": "connected"},
        )
    if answer == "disconnected":
        return CheckResult(
            "vpn_tunnel_state",
            label,
            "info",
            "연결 여부를 자동으로 확인하지 못했습니다. 선택하신 ‘미연결’을 참고합니다.",
            tech,
            evidence=evidence,
            facts={"tunnel": "unknown", "user_answer": "disconnected"},
        )
    return CheckResult(
        "vpn_tunnel_state",
        label,
        "unknown",
        "VPN 연결 여부를 자동으로 확인하지 못했습니다.",
        tech,
        "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 시도해 주세요.",
        evidence=evidence,
        facts={"tunnel": "unknown"},
    )


def check_process_runtime(_log: LogFn | None = None) -> CheckResult:
    from app.vpn_monitor import _f5_process_running

    running = _f5_process_running()
    if running is True:
        return CheckResult(
            "process_runtime",
            "VPN 프로세스",
            "ok",
            "F5 VPN 관련 프로세스가 실행 중입니다. 실행 중만으로 연결 정상은 아닙니다.",
            "process=running",
        )
    if running is False:
        return CheckResult(
            "process_runtime",
            "VPN 프로세스",
            "info",
            "F5 VPN 관련 프로세스가 실행 중이 아닙니다. 미실행만으로 프로그램 오류로 단정하지 않습니다.",
            "process=not_running",
            "프로그램을 실행한 뒤에도 바로 종료되면 로그를 저장해 주세요.",
        )
    return CheckResult(
        "process_runtime",
        "VPN 프로세스",
        "unknown",
        "프로세스 상태를 확인하지 못했습니다.",
        "process=query_failed",
    )


def check_tcp_vpn(_log: LogFn | None = None) -> CheckResult:
    from app.resolve import resolve_vpn_fqdn
    from app.dest_test import test_destination

    host, _src = resolve_vpn_fqdn()
    if not host:
        return CheckResult(
            "tcp_vpn",
            "VPN 서버 TCP 연결",
            "skip",
            "VPN 주소가 없어 TCP 검사를 건너뛰었습니다.",
            "",
            blocks_followup=True,
            facts={"skip_reason": "input_missing"},
        )
    result = test_destination(host, 443, do_https=False, log=_log)
    if result.tcp_ok:
        return CheckResult(
            "tcp_vpn",
            "VPN 서버 TCP 연결",
            "ok",
            f"VPN 서버 TCP(443) 연결에 성공했습니다. ({host})",
            result.tcp_detail,
            evidence=[result.tcp_detail],
        )
    return CheckResult(
        "tcp_vpn",
        "VPN 서버 TCP 연결",
        "suspect",
        f"VPN 서버 TCP(443) 연결에 실패했습니다. ({host}) 네트워크·방화벽·주소 오류일 수 있습니다.",
        result.tcp_detail,
        "입력 주소와 네트워크를 확인하세요.",
        blocks_followup=True,
        evidence=[result.tcp_detail],
    )


def check_tls_vpn(_log: LogFn | None = None) -> CheckResult:
    from app.resolve import resolve_vpn_fqdn
    from app.dest_test import test_destination

    host, _src = resolve_vpn_fqdn()
    if not host:
        return CheckResult(
            "tls_vpn",
            "VPN 서버 TLS 검증",
            "skip",
            "VPN 주소가 없어 TLS 검사를 건너뛰었습니다.",
            "",
            facts={"skip_reason": "input_missing"},
        )
    result = test_destination(host, 443, do_https=True, log=_log)
    if result.tls_ok is True:
        return CheckResult(
            "tls_vpn",
            "VPN 서버 TLS 검증",
            "ok",
            "VPN 서버 TLS 인증서 검증에 성공했습니다.",
            result.tls_detail,
            evidence=[result.tls_detail],
        )
    if result.tls_ok is False and "실행 안 함" in (result.tls_detail or ""):
        return CheckResult(
            "tls_vpn",
            "VPN 서버 TLS 검증",
            "skip",
            "TCP 연결 전에 TLS 검사를 수행하지 않았습니다. 인증서 오류로 보지 않습니다.",
            result.tls_detail,
            facts={"skip_reason": "predecessor", "because": "tcp"},
        )
    if result.tls_ok is False:
        cause = _tls_cause(result.tls_detail)
        return CheckResult(
            "tls_vpn",
            "VPN 서버 TLS 검증",
            "suspect",
            _server_tls_detail(cause),
            f"tls_cause={cause}",
            "기술지원 자료를 저장해 담당자에게 전달해 주세요. "
            "코드 서명 인증서 설치, 재설치, 네트워크 초기화는 하지 않습니다.",
            evidence=[f"tls_cause={cause}"],
            facts={"cert_scope": "server_tls", "tls_cause": cause},
        )
    return CheckResult(
        "tls_vpn",
        "VPN 서버 TLS 검증",
        "skip",
        "TCP 연결 실패로 TLS 검사를 수행하지 못했습니다.",
        result.tls_detail or result.tcp_detail,
        facts={"skip_reason": "predecessor", "because": "tcp"},
    )


def check_https_public(_log: LogFn | None = None) -> CheckResult:
    from app.dest_test import test_destination

    result = test_destination("www.microsoft.com", 443, do_https=True, log=_log)
    mode, _path, _tech, _failed, _leftover, tunnel = _route_snapshot()
    if result.https_ok:
        detail = "외부 HTTPS 샘플 접근에 성공했습니다. 이 결과만으로 전체 인터넷·VPN 정상으로 보지 않습니다."
        if mode == "full" and tunnel == "connected":
            detail = "Full Tunnel 형태에서도 이 HTTPS 샘플은 응답했습니다. 응답 시간이나 Ping과 혼동하지 않습니다."
        return CheckResult(
            "https_public",
            "외부 HTTPS 접근",
            "ok",
            detail,
            result.https_detail,
            evidence=[result.https_detail],
            facts={"public_stage": "https", "tunnel_mode": mode, "tunnel_state": tunnel},
        )
    tls_ran = result.tls_ok is False and "실행 안 함" not in (result.tls_detail or "")
    if tls_ran:
        stage = "tls"
    elif not result.tcp_ok:
        stage = "connect"
    elif not result.dns_ok:
        stage = "dns"
    else:
        stage = "https"
    if tunnel == "connected" and result.dns_ok and stage == "https":
        if mode == "full":
            block = "full_tunnel_possible"
            detail = (
                "외부 HTTPS 샘플 접근에 실패했습니다. 터널은 연결되어 있고 Full Tunnel 형태 경로가 보입니다. "
                "고객사 인터넷 차단 정책일 수 있으나 Full Tunnel만으로 정상 상태를 확정하지 않으며 PC 네트워크 오류로도 단정하지 않습니다."
            )
        else:
            block = "policy_possible"
            detail = (
                "외부 HTTPS 샘플 접근에 실패했습니다. "
                "터널은 연결되어 있고 이름 조회는 되므로 고객사 인터넷 차단 정책일 수 있습니다. PC 장애로 단정하지 않습니다."
            )
    else:
        block = "unconfirmed"
        detail = (
            "외부 HTTPS 샘플 접근에 실패했습니다. "
            "DNS·TCP·TLS·HTTPS를 구분해 기록했습니다. ICMP 실패만으로 이 결과를 만들지 않습니다."
        )
    return CheckResult(
        "https_public",
        "외부 HTTPS 접근",
        "suspect",
        detail,
        result.https_detail or result.tls_detail or result.tcp_detail,
        "네트워크 초기화, 재설치, 라우팅 삭제는 하지 않습니다.",
        evidence=[result.https_detail or "", result.tcp_detail or "", result.tls_detail or ""],
        facts={"public_stage": stage, "internet_block": block, "tunnel_mode": mode, "tunnel_state": tunnel},
    )


def check_latency_user_target(_log: LogFn | None = None) -> CheckResult:
    host, port, do_https, _unk = _user_target()
    if not host:
        return CheckResult(
            "latency_user_target",
            "업무 시스템 응답 시간",
            "skip",
            "업무 시스템 주소가 없어 대상 지연 측정을 건너뛰었습니다.",
            "",
            facts={"skip_reason": "optional"},
        )
    times: list[float] = []
    err = ""
    for _ in range(2):
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=10):
                times.append((time.perf_counter() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            break
    if not times:
        return CheckResult(
            "latency_user_target",
            "업무 시스템 응답 시간",
            "unknown",
            f"업무 시스템({host}:{port}) 응답 시간을 측정하지 못했습니다.",
            err,
            "연결 실패와 지연을 구분하려면 TCP/HTTPS 검사 결과를 함께 보세요.",
        )
    avg = sum(times) / len(times)
    tech = f"samples_ms={[round(t, 1) for t in times]} avg={avg:.1f} measure=tcp_connect"
    facts = {"measure": "response_time", "stage": "tcp", "samples": str(len(times))}
    if avg > 500:
        return CheckResult(
            "latency_user_target",
            "업무 시스템 응답 시간",
            "info",
            f"업무 시스템 TCP 연결 시간 평균 {avg:.0f}ms ({len(times)}회) 입니다. HTTPS 응답 시간이나 전송 속도가 아니며, 이것만으로 느리다고 확정하지 않습니다.",
            tech,
            "지연만으로 재설치나 네트워크 초기화를 하지 않습니다.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_user_target",
        "업무 시스템 응답 시간",
        "ok",
        f"업무 시스템 TCP 연결 시간 평균 {avg:.0f}ms ({len(times)}회) 입니다. 전송 속도 측정이 아닙니다.",
        tech,
        evidence=[tech],
        facts=facts,
    )


def check_acl_admin_hint(_log: LogFn | None = None) -> CheckResult:
    """ACL/권한 안내는 실제 목적지 통신 결과에 따라 분기한다 (고정 needs_admin 금지)."""
    host, port, do_https, _unknown = _user_target()
    if not host:
        return CheckResult(
            "acl_admin_hint",
            "접근 권한 안내",
            "info",
            "업무 시스템 주소가 없어 ACL·방화벽·권한 문제는 확인하지 않았습니다.",
            "no destination — guidance skipped",
        )

    from app.dest_test import test_destination

    if do_https:
        protocol = "https"
    elif port == 80:
        protocol = "http"
    else:
        protocol = "tcp"
    result = test_destination(host, port, protocol=protocol, log=_log)
    dns_ok = bool(result.dns_ok)
    tcp_ok = bool(result.tcp_ok)
    if protocol == "https":
        app_ok: bool | None = bool(result.https_ok) if result.https_ok is not None else None
        app_detail = result.https_detail or ""
    elif protocol == "http":
        app_ok = bool(result.http_ok) if result.http_ok is not None else None
        app_detail = result.http_detail or ""
    else:
        app_ok = None
        app_detail = ""

    from app.vpn_monitor import probe_vpn_tunnel_state

    tunnel_state, _tev = probe_vpn_tunnel_state()
    via_note = (
        f"VPN 연결 자동 감지: {tunnel_state}. "
        "통신이 되어도 VPN 경유 여부와 업무 화면 사용 가능은 따로 확인해야 합니다."
    )

    if dns_ok and tcp_ok and (app_ok is not False):
        app_part = f" 서비스 응답도 확인됨({app_detail})." if app_ok else ""
        layer = "·서비스" if app_ok else ""
        return CheckResult(
            "acl_admin_hint",
            "사내 시스템 통신 결과",
            "info",
            f"입력한 주소({host}:{port})로 이름 조회·연결{layer} 응답이 확인되었습니다.{app_part} "
            "이 결과는 네트워크 도달 범위만 의미하며, 로그인 후 업무 기능 사용 가능 여부와는 다를 수 있습니다. "
            + via_note,
            f"dns={dns_ok} tcp={tcp_ok} app={app_ok} protocol={protocol} tunnel={tunnel_state}",
            "실제 업무 화면에서 문제가 계속되면 담당자에게 문의해 주세요.",
            evidence=[result.dns_detail or "", result.tcp_detail or "", app_detail, via_note],
        )

    if not dns_ok:
        return CheckResult(
            "acl_admin_hint",
            "사내 시스템 이름 조회 실패",
            "suspect",
            f"입력한 주소({host})의 이름 조회에 실패했습니다. VPN DNS·터널 또는 서버 측 문제일 수 있습니다.",
            result.dns_detail,
            "주소 확인 후 다시 점검하거나, 계속되면 담당자에게 문의해 주세요.",
            evidence=[result.dns_detail or "", via_note],
        )
    if not tcp_ok:
        return CheckResult(
            "acl_admin_hint",
            "사내 시스템 TCP 연결 실패",
            "suspect",
            f"TCP 연결에 실패했습니다({host}:{port}). ACL·방화벽·서버 상태일 수 있으며 PC 단독 문제로 단정하지 않습니다.",
            result.tcp_detail,
            "기술지원 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요.",
            evidence=[result.tcp_detail or "", via_note],
        )
    # App-layer failure after DNS+TCP ok
    return CheckResult(
        "acl_admin_hint",
        "사내 시스템 서비스 응답 실패",
        "suspect",
        f"네트워크 연결은 되었으나 서비스 응답을 확인하지 못했습니다({host}:{port}). "
        "서버·인증서·애플리케이션 권한 문제일 수 있습니다.",
        app_detail or result.tls_detail or "",
        "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        evidence=[app_detail, result.tls_detail or "", via_note],
    )


def check_security_soft_hint(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "security_soft_hint",
        "보안·프록시 프로그램 안내 (참고)",
        "info",
        "보안·프록시 프로그램과 충돌이 의심되면 보안 기능을 임의로 끄지 말고 결과·로그를 저장해 관리자에게 예외 확인을 요청하세요.",
        "manual review — reference guidance",
    )


def check_error_message_hint(_log: LogFn | None = None) -> CheckResult:
    """Branch by user-entered error_text field only (never symptom title / extra note)."""
    from app.user_info import get_user_info

    info = get_user_info()
    from app.user_info import redact_sensitive_text

    text = redact_sensitive_text((info.error_text or "").strip())
    if not text:
        return CheckResult(
            "error_message_hint",
            "오류 메시지",
            "skip",
            "오류 메시지가 입력되지 않아 문구 분석을 생략했습니다.",
            "",
            "화면에 보인 오류 문구가 있다면 기본 정보에 입력한 뒤 다시 점검해 주세요.",
            facts={"skip_reason": "optional"},
        )
    low = text.lower()
    kind = _auth_category(text)
    if kind:
        facts = {"auth_cause": kind}
        if kind == "policy":
            facts["access_limit"] = "policy"
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "needs_admin",
            _AUTH_GUIDE[kind],
            f"auth_cause={kind}",
            "문구의 종류만 기록했습니다. 비밀번호나 OTP 값은 저장하지 않습니다.",
            facts=facts,
        )
    if "서버에 연결할 수 없" in text or "cannot connect" in low:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "suspect",
            "「서버에 연결할 수 없습니다」 유형으로 보입니다. 주소·DNS·HTTPS·TLS를 함께 확인합니다.",
            redact_sensitive_text(text)[:200],
            "서버 접근 점검 결과를 확인하세요. TLS 1.2만의 문제로 단정하지 않습니다.",
        )
    if "연결 장치" in text or "network access" in low:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "suspect",
            "「네트워크 접속 연결 장치를 찾을 수 없습니다」 유형으로 보입니다.",
            redact_sensitive_text(text)[:200],
            "어댑터·구성 요소 검사 결과를 확인하세요. 필요 시 기술지원 자료를 저장해 주세요.",
        )
    if "해지" in text or "revocation" in low or "crl" in low:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "needs_admin",
            "인증서 해지 확인 오류로 보입니다. 해지 확인을 끄는 방법은 권장하지 않습니다.",
            redact_sensitive_text(text)[:200],
            "기술지원 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요.",
        )
    if "초기화" in text:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "info",
            "「초기화 중」 관련 문구가 포함되어 있습니다. ‘초기화 중 화면에서 멈춰요’ 증상 점검이 더 적합할 수 있습니다.",
            redact_sensitive_text(text)[:200],
        )
    return CheckResult(
        "error_message_hint",
        "오류 메시지 기록",
        "info",
        "입력하신 오류 문구를 기록했습니다. 알려진 자동 분류 규칙에 해당하지 않으며, 문구만으로 PC 장애로 판정하지 않습니다.",
        text[:200],
        "기술지원 자료와 함께 고객사 VPN 담당자에게 전달해 주세요.",
    )


def check_tunnel_init_hint(_log: LogFn | None = None) -> CheckResult:
    relation = _client_log_relation(read_client_log_excerpt())
    if relation == "related":
        return CheckResult(
            "tunnel_init_hint",
            "초기화 중 안내 (참고)",
            "suspect",
            "장애 시각과 가까운 클라이언트 로그에 초기화 또는 터널 실패 기록이 있습니다. "
            "서비스와 장치가 정상이면 재시작하거나 삭제하지 않습니다.",
            "log_related=yes",
            "기술지원 자료를 모아 담당자에게 전달해 주세요.",
            fix_action="collect_logs",
            facts={"log_related": "yes"},
        )
    if relation == "unknown":
        detail = "클라이언트 로그는 있으나 장애 시각을 알 수 없어 이번 멈춤의 원인으로 확정하지 않습니다."
    elif relation == "unrelated":
        detail = "클라이언트 로그가 장애 시각과 맞지 않거나 실패 기록이 없어 원인으로 보지 않습니다."
    else:
        detail = (
            "「초기화 중」 멈춤은 PC 서비스·어댑터·Miniport 이상 또는 서버 세션 문제일 수 있습니다. "
            "장애 시각과 맞는 클라이언트 로그는 확인되지 않았습니다."
        )
    return CheckResult(
        "tunnel_init_hint",
        "초기화 중 안내 (참고)",
        "info",
        detail,
        f"log_related={relation}",
        facts={"log_related": relation},
    )


_EXPECTED_MINIPORTS: tuple[tuple[str, str, str], ...] = (
    ("WAN Miniport (IKEv2)", "ms_agilevpnminiport", "ms_agilevpnminiport"),
    ("WAN Miniport (IP)", "ms_ndiswanip", "ms_ndiswanip"),
    ("WAN Miniport (IPv6)", "ms_ndiswanipv6", "ms_ndiswanipv6"),
    ("WAN Miniport (L2TP)", "ms_l2tpminiport", "ms_l2tpminiport"),
    ("WAN Miniport (Network Monitor)", "ms_ndiswanbh", "ms_ndiswanbh"),
    ("WAN Miniport (PPPOE)", "ms_pppoeminiport", "ms_pppoeminiport"),
    ("WAN Miniport (PPTP)", "ms_pptpminiport", "ms_pptpminiport"),
    ("WAN Miniport (SSTP)", "ms_sstpminiport", "ms_sstpminiport"),
)


def _parse_pnputil_net_devices(text: str) -> list[dict[str, object]]:
    """Parse `pnputil /enum-devices /class Net /ids` output into device dicts."""
    devices: list[dict[str, object]] = []
    cur: dict[str, object] | None = None
    last_field = ""

    def _flush() -> None:
        nonlocal cur
        if cur and cur.get("instance_id"):
            devices.append(cur)
        cur = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            _flush()
            last_field = ""
            continue
        if line.startswith(" ") and cur is not None and last_field == "hardware_ids":
            hw = line.strip()
            if hw:
                cast_list = cur.setdefault("hardware_ids", [])
                if isinstance(cast_list, list):
                    cast_list.append(hw)
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k in ("instance id", "인스턴스 id"):
            _flush()
            cur = {
                "instance_id": v,
                "description": "",
                "status": "",
                "problem_code": "",
                "hardware_ids": [],
            }
            last_field = "instance_id"
        elif cur is not None:
            if k in ("device description", "장치 설명"):
                cur["description"] = v
                last_field = "description"
            elif k in ("status", "상태"):
                cur["status"] = v
                last_field = "status"
            elif k in ("problem code", "문제 코드"):
                cur["problem_code"] = v
                last_field = "problem_code"
            elif k in ("hardware ids", "하드웨어 id"):
                hw_list = cur.setdefault("hardware_ids", [])
                if isinstance(hw_list, list) and v:
                    hw_list.append(v)
                last_field = "hardware_ids"
            else:
                last_field = ""
    _flush()
    return devices


def _match_miniport_type(dev: dict[str, object]) -> str | None:
    """Match a parsed PnP device to one of the 8 canonical WAN Miniport names."""
    hw_ids = [str(h).lower() for h in (dev.get("hardware_ids") or [])]  # type: ignore[union-attr]
    inst = str(dev.get("instance_id") or "").lower()
    desc = str(dev.get("description") or "").lower()

    for name, hwid, inst_tok in _EXPECTED_MINIPORTS:
        if any(h == hwid or h.endswith("\\" + hwid) for h in hw_ids):
            return name
    for name, _hwid, inst_tok in _EXPECTED_MINIPORTS:
        if inst_tok in inst:
            return name
    for name, _hwid, _inst_tok in _EXPECTED_MINIPORTS:
        if name.lower() in desc:
            return name
    return None


def _is_disconnected_status(status: str) -> bool:
    low = status.lower()
    return any(tok in low for tok in ("disconnected", "연결 끊김", "연결되지 않음", "not present"))


def _is_started_status(status: str) -> bool:
    low = status.lower()
    return any(tok in low for tok in ("started", "시작됨"))


def _evaluate_wan_miniports(devices: list[dict[str, object]]) -> CheckResult:
    grouped_active: dict[str, list[dict[str, object]]] = {n: [] for n, _, _ in _EXPECTED_MINIPORTS}
    grouped_hidden: dict[str, int] = {n: 0 for n, _, _ in _EXPECTED_MINIPORTS}

    for dev in devices:
        mtype = _match_miniport_type(dev)
        if not mtype:
            continue
        status = str(dev.get("status") or "")
        if _is_disconnected_status(status):
            grouped_hidden[mtype] += 1
        else:
            grouped_active[mtype].append(dev)

    missing: list[str] = []
    errored: list[str] = []
    duplicates: list[str] = []
    hidden_notes: list[str] = []
    evidence: list[str] = []

    for name, _, _ in _EXPECTED_MINIPORTS:
        active = grouped_active[name]
        hidden_n = grouped_hidden[name]
        if not active:
            missing.append(name)
            extra = f" (숨김/미연결 잔존 {hidden_n}개)" if hidden_n else ""
            evidence.append(f"{name}: 누락 | 상태: 미존재{extra}")
            if hidden_n:
                hidden_notes.append(f"{name} 숨김 {hidden_n}개")
            continue

        # Evaluate active instances of this type without double-counting duplicates
        if len(active) > 1:
            duplicates.append(f"{name}({len(active)}개)")
        if hidden_n:
            hidden_notes.append(f"{name} 숨김 {hidden_n}개")

        bad_inst = None
        for d in active:
            st = str(d.get("status") or "Unknown")
            pcode = str(d.get("problem_code") or "").strip()
            has_prob = bool(pcode and pcode not in ("0", "0x0", "00000000"))
            if has_prob or not _is_started_status(st):
                bad_inst = (st, pcode)
                break

        dup_note = f" · 중복 등록 {len(active)}개" if len(active) > 1 else ""
        hid_note = f" · 숨김 잔존 {hidden_n}개" if hidden_n else ""
        if bad_inst is not None:
            st, pcode = bad_inst
            err_str = f"오류 코드: {pcode}" if pcode else f"비정상 상태: {st}"
            errored.append(f"{name} ({err_str})")
            evidence.append(f"{name}: 존재 | 상태: {st} | {err_str}{dup_note}{hid_note}")
        else:
            st = str(active[0].get("status") or "Started")
            evidence.append(f"{name}: 존재 | 상태: {st} | 오류 코드: 없음{dup_note}{hid_note}")

    present_types = len(_EXPECTED_MINIPORTS) - len(missing)
    tech = (
        f"present_types={present_types}/{len(_EXPECTED_MINIPORTS)}, "
        f"missing={len(missing)}, errored={len(errored)}, "
        f"duplicates={len(duplicates)}, hidden={len(hidden_notes)}"
    )

    if missing or errored:
        parts: list[str] = []
        if missing:
            parts.append(f"누락 {len(missing)}종({', '.join(m.removeprefix('WAN Miniport ') for m in missing)})")
        if errored:
            parts.append(f"오류/비활성 {len(errored)}종")
        return CheckResult(
            "wan_miniport_hint",
            "WAN Miniport 장치",
            "pc_issue",
            f"WAN Miniport 8종 중 이상 확인 — {' / '.join(parts)}. "
            "(장치 누락·오류가 확인되었으나 이 자체가 VPN 장애의 유일한 원인이라고 단정하지 않습니다.)",
            tech,
            "「WAN Miniport 복구」로 삭제 및 장치 재검색을 실행한 뒤 재진단해 보세요.",
            fix_action="repair_wan_miniport",
            evidence=evidence,
            facts={"miniport_fault": "error" if errored else "missing"},
        )

    if duplicates or hidden_notes:
        notes = []
        if duplicates:
            notes.append(f"중복 등록: {', '.join(duplicates)}")
        if hidden_notes:
            notes.append(f"숨김 장치: {', '.join(hidden_notes)}")
        return CheckResult(
            "wan_miniport_hint",
            "WAN Miniport 장치",
            "suspect",
            f"WAN Miniport 8종은 모두 시작 상태입니다. 중복 등록이나 숨김 장치만 있고 누락·오류는 없습니다 "
            f"({'; '.join(notes)}). 정상 장치는 삭제하거나 다시 시작하지 않습니다.",
            tech,
            evidence=evidence,
            facts={"miniport_fault": "duplicate"},
        )

    return CheckResult(
        "wan_miniport_hint",
        "WAN Miniport 장치",
        "ok",
        f"WAN Miniport 8종({present_types}/8)이 모두 정상(Started) 상태입니다.",
        tech,
        evidence=evidence,
        facts={"miniport_fault": "ok"},
    )


def check_wan_miniport_hint(_log: LogFn | None = None) -> CheckResult:
    code, out = _run(["pnputil", "/enum-devices", "/class", "Net", "/ids"], timeout=20)
    if code != 0 or not out.strip():
        return CheckResult(
            "wan_miniport_hint",
            "WAN Miniport 장치",
            "unknown",
            "WAN Miniport 장치 목록을 조회하지 못했습니다 (pnputil 실행 실패 또는 권한 부족).",
            f"rc={code}, out={out.strip()[:160]}",
            "관리자 권한으로 실행 중인지 확인한 뒤 다시 진단해 주세요.",
            evidence=[f"pnputil 종료 코드: {code}"],
        )
    devices = _parse_pnputil_net_devices(out)
    if not devices:
        return CheckResult(
            "wan_miniport_hint",
            "WAN Miniport 장치",
            "unknown",
            "네트워크 장치 목록을 파싱할 수 없어 WAN Miniport 상태를 확인하지 못했습니다.",
            out.strip()[:160],
            evidence=["pnputil 출력에서 네트워크 장치를 식별하지 못함"],
        )
    return _evaluate_wan_miniports(devices)


def check_bigip_possible_hint(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "bigip_possible_hint",
        "서버 측 확인 안내 (참고)",
        "info",
        "PC 측 자동 진단에서 원인이 확인되지 않으면 BIG-IP 서버 로그·세션 확인이 필요할 수 있습니다.",
        "do not assume PC-only — reference guidance",
    )


def check_latency_dns(_log: LogFn | None = None) -> CheckResult:
    host = "www.microsoft.com"
    times: list[float] = []
    err = ""
    for _ in range(3):
        t0 = time.perf_counter()
        try:
            socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
            times.append((time.perf_counter() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            break
    if not times:
        return CheckResult(
            "latency_dns",
            "DNS 응답 시간",
            "unknown",
            "이름 조회에 실패해 응답 시간을 측정할 수 없습니다. 측정 실패만으로 PC DNS 손상이나 복구 필요성을 단정하지 않습니다.",
            err,
            evidence=[f"{host}: {err}"],
            facts={"measure": "response_time", "stage": "dns"},
        )
    avg = sum(times) / len(times)
    tech = f"samples_ms={[round(t, 1) for t in times]} avg={avg:.1f} measure=response_time"
    facts = {"measure": "response_time", "stage": "dns", "samples": str(len(times))}
    if avg > 500:
        return CheckResult(
            "latency_dns",
            "DNS 응답 시간",
            "info",
            f"이름 조회 응답 시간이 깁니다 (평균 {avg:.0f}ms, {len(times)}회). 전송 속도가 아니며, 비교 대상 없이 VPN 때문에 느리다고 확정하지 않습니다.",
            tech,
            "지연만으로 재설치나 네트워크 초기화를 하지 않습니다.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_dns",
        "DNS 응답 시간",
        "ok",
        f"이름 조회 응답 시간 평균 {avg:.0f}ms ({len(times)}회) 입니다. 전송 속도 측정이 아닙니다.",
        tech,
        facts=facts,
    )


def check_latency_https(_log: LogFn | None = None) -> CheckResult:
    url = "https://www.microsoft.com/"
    times: list[float] = []
    last = ""
    for _ in range(2):
        t0 = time.perf_counter()
        try:
            req = Request(url, method="HEAD")
            with urlopen(req, timeout=12) as resp:  # noqa: S310
                last = str(getattr(resp, "status", ""))
            times.append((time.perf_counter() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            break
    if not times:
        return CheckResult(
            "latency_https",
            "HTTPS 응답 시간",
            "unknown",
            "HTTPS 응답 시간을 측정하지 못했습니다. DNS나 TCP 연결과 구분되며, 측정 실패만으로 복구하지 않습니다.",
            last,
            evidence=[last],
            facts={"measure": "response_time", "stage": "https"},
        )
    avg = sum(times) / len(times)
    tech = f"samples_ms={[round(t, 1) for t in times]} avg={avg:.1f} last={last} measure=response_time"
    facts = {"measure": "response_time", "stage": "https", "samples": str(len(times))}
    if avg > 3000:
        return CheckResult(
            "latency_https",
            "HTTPS 응답 시간",
            "info",
            f"HTTPS 응답 시간이 깁니다 (평균 {avg:.0f}ms, {len(times)}회). 전송 속도가 아니며 DNS·TCP 지연과 구분합니다. 비교 기준 없이 VPN 때문이라고 확정하지 않습니다.",
            tech,
            "지연만으로 재설치나 네트워크 초기화를 하지 않습니다.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_https",
        "HTTPS 응답 시간",
        "ok",
        f"HTTPS 응답 시간 평균 {avg:.0f}ms ({len(times)}회) 입니다. 전송 속도 측정이 아닙니다.",
        tech,
        facts=facts,
    )


CHECKS: dict[str, Callable[[LogFn | None], CheckResult]] = {
    "install_presence": check_install_presence,
    "component_files": check_component_files,
    "client_binary": check_client_binary,
    "installer_signature": check_installer_signature,
    "cert_sectigo_chain": check_cert_sectigo_chain,
    "windows_installer": check_windows_installer,
    "install_transaction": check_install_transaction,
    "install_reboot_wait": check_install_reboot_wait,
    "install_storage": check_install_storage,
    "msi_product_events": check_msi_product_events,
    "security_install_block": check_security_install_block,
    "installer_file_health": check_installer_file_health,
    "app_launch_crash": check_app_launch_crash,
    "leftover_install": check_leftover_install,
    "admin_elevation": check_admin_elevation,
    "f5_services": check_f5_services,
    "os_vpn_services": check_os_vpn_services,
    "vpn_adapter": check_vpn_adapter,
    "vpn_tunnel_state": check_vpn_tunnel_state,
    "process_runtime": check_process_runtime,
    "internet_basic": check_internet_basic,
    "proxy_settings": check_proxy_settings,
    "routing_default": check_routing_default,
    "vpn_fqdn_config": check_vpn_fqdn_config,
    "dns_vpn": check_dns_vpn,
    "tcp_vpn": check_tcp_vpn,
    "https_vpn": check_https_vpn,
    "tls_vpn": check_tls_vpn,
    "dns_public": check_dns_public,
    "https_public": check_https_public,
    "internal_target_config": check_internal_target_config,
    "internal_target_user": check_internal_target_user,
    "dns_internal": check_dns_internal,
    "https_internal": check_https_internal,
    "dns_user_target": check_dns_user_target,
    "tcp_user_target": check_tcp_user_target,
    "https_user_target": check_https_user_target,
    "auth_failure_hint": check_auth_failure_hint,
    "auth_policy_guidance": check_auth_policy_guidance,
    "session_admin_hint": check_session_admin_hint,
    "tunnel_policy_hint": check_tunnel_policy_hint,
    "policy_internet_note": check_policy_internet_note,
    "slow_scope_note": check_slow_scope_note,
    "acl_admin_hint": check_acl_admin_hint,
    "security_soft_hint": check_security_soft_hint,
    "error_message_hint": check_error_message_hint,
    "tunnel_init_hint": check_tunnel_init_hint,
    "wan_miniport_hint": check_wan_miniport_hint,
    "bigip_possible_hint": check_bigip_possible_hint,
    "latency_dns": check_latency_dns,
    "latency_https": check_latency_https,
    "latency_user_target": check_latency_user_target,
    "endpoint_inspect_hint": check_endpoint_inspect_hint,
    "browser_helper_hint": check_browser_helper_hint,
    "reconnect_hint": check_reconnect_hint,
    "update_fail_hint": check_update_fail_hint,
    "post_disconnect_net_hint": check_post_disconnect_net_hint,
}

# If predecessor failed/skipped with blocks_followup, skip these
_FOLLOWUPS: dict[str, tuple[str, ...]] = {
    "vpn_fqdn_config": ("dns_vpn", "tcp_vpn", "https_vpn", "tls_vpn"),
    "dns_vpn": ("tcp_vpn", "https_vpn", "tls_vpn"),
    "tcp_vpn": ("https_vpn", "tls_vpn"),
    "internal_target_config": ("dns_internal", "https_internal", "dns_user_target", "tcp_user_target", "https_user_target", "latency_user_target"),
    "internal_target_user": ("dns_user_target", "tcp_user_target", "https_user_target", "latency_user_target", "dns_internal", "https_internal"),
    "dns_user_target": ("tcp_user_target", "https_user_target", "latency_user_target"),
    "dns_internal": ("https_internal",),
    "internet_basic": (),
}


CHECK_PROGRESS_LABELS: dict[str, str] = {
    "install_presence": "Edge Client 설치 여부",
    "component_files": "필수 구성 요소 파일",
    "client_binary": "VPN 프로그램 실행 파일",
    "installer_signature": "설치 파일 서명",
    "cert_sectigo_chain": "루트 인증서",
    "windows_installer": "Windows Installer 서비스",
    "install_transaction": "다른 설치 작업",
    "install_reboot_wait": "재부팅 대기",
    "install_storage": "디스크와 TEMP",
    "msi_product_events": "MSI 설치 이벤트",
    "security_install_block": "보안 정책 차단",
    "installer_file_health": "설치 파일 접근",
    "app_launch_crash": "실행 직후 종료",
    "leftover_install": "이전 설치 잔여물",
    "admin_elevation": "관리자 권한",
    "f5_services": "F5 관련 서비스",
    "os_vpn_services": "Windows VPN 서비스",
    "vpn_adapter": "VPN 어댑터",
    "vpn_tunnel_state": "VPN 연결 상태",
    "process_runtime": "VPN 프로그램 실행 상태",
    "wan_miniport_hint": "WAN Miniport 상태",
    "vpn_fqdn_config": "VPN 접속 주소 설정",
    "dns_vpn": "VPN 서버 이름 조회",
    "tcp_vpn": "VPN 서버 연결",
    "https_vpn": "VPN 서버 보안 연결",
    "tls_vpn": "VPN 서버 인증서",
    "proxy_settings": "프록시 설정",
    "dns_public": "인터넷 이름 조회",
    "internet_basic": "기본 인터넷 연결",
    "internal_target_user": "업무 시스템 주소",
    "internal_target_config": "업무 시스템 주소",
    "dns_user_target": "업무 시스템 이름 조회",
    "tcp_user_target": "업무 시스템 연결",
    "https_user_target": "업무 시스템 서비스 응답",
    "latency_user_target": "업무 시스템 응답 시간",
    "dns_internal": "사내 이름 조회",
    "https_internal": "사내 서비스 응답",
    "auth_policy_guidance": "인증 정책 안내",
    "auth_failure_hint": "인증 안내",
    "acl_admin_hint": "사내 시스템 접근 결과",
    "session_admin_hint": "세션·정책 안내",
    "security_soft_hint": "보안 프로그램 안내",
    "tunnel_init_hint": "초기화 화면 안내",
    "bigip_possible_hint": "서버 측 가능 원인",
    "reconnect_hint": "재연결 안내",
    "update_fail_hint": "업데이트 실패 안내",
    "post_disconnect_net_hint": "연결 종료 후 네트워크",
    "endpoint_inspect_hint": "PC 보안 검사 구성 요소",
    "error_message_hint": "오류 메시지 분석",
    "policy_internet_note": "인터넷 정책 안내",
    "slow_scope_note": "속도 점검 범위 안내",
    "browser_helper_hint": "브라우저 도우미",
}


# Symptoms that assume an active VPN tunnel before destination checks make sense.
_VPN_PREMISED_SYMPTOMS = frozenset({"no_internet_after", "no_internal", "slow"})
# Destination / reachability checks gated when tunnel is not connected (or mismatch).
_VPN_DEST_CHECK_IDS = frozenset(
    {
        "dns_public",
        "https_public",
        "internet_basic",
        "policy_internet_note",
        "dns_user_target",
        "tcp_user_target",
        "https_user_target",
        "dns_internal",
        "https_internal",
        "latency_dns",
        "latency_https",
        "latency_user_target",
        "acl_admin_hint",
    }
)


def run_diagnosis(
    symptom_id: str,
    symptom_title: str,
    check_ids: list[str] | tuple[str, ...],
    log: LogFn | None = None,
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> DiagnosisReport:
    global _COMPONENT_CACHE  # noqa: PLW0603
    from app.dest_test import clear_destination_cache
    from app.diag_log import append_diag_event

    started = time.strftime("%Y-%m-%d %H:%M:%S")
    report = DiagnosisReport(
        symptom_id=symptom_id,
        symptom_title=symptom_title,
        started_at=started,
    )
    clear_destination_cache()
    append_diag_event(f"diagnosis_start symptom={symptom_id} checks={len(check_ids)}")
    # Deduplicate check_ids while preserving order (prevents duplicate checks in full_scan)
    unique_ids = list(dict.fromkeys(check_ids))
    f5_check_ids = {
        "install_presence",
        "component_files",
        "client_binary",
        "f5_services",
        "leftover_install",
        "endpoint_inspect_hint",
        "browser_helper_hint",
    }
    try:
        if any(cid in f5_check_ids for cid in unique_ids):
            if cancel_check and cancel_check():
                report.cancelled = True
                report.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
                append_diag_event(f"diagnosis_cancelled_early symptom={symptom_id}")
                return report
            try:
                from app.f5_components import collect_components

                _COMPONENT_CACHE = collect_components()
            except Exception:  # noqa: BLE001
                _COMPONENT_CACHE = None

        skip_reasons: dict[str, str] = {}
        total = len(unique_ids)
        completed = 0
        for idx, cid in enumerate(unique_ids, start=1):
            if cancel_check and cancel_check():
                report.cancelled = True
                if log:
                    log("사용자 중지 요청으로 남은 점검 항목을 중단했습니다.")
                break
            fn = CHECKS.get(cid)
            start_label = CHECK_PROGRESS_LABELS.get(cid, "점검 항목")
            if progress_cb:
                try:
                    # completed count must not advance until the check finishes
                    progress_cb(completed, total, f"진행 중 · {start_label}")
                except Exception:  # noqa: BLE001
                    pass
            if cid in skip_reasons:
                reason = skip_reasons[cid]
                if reason == "vpn_disconnected":
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        "VPN이 연결되지 않아 이 항목은 실행하지 않았습니다. "
                        "VPN 연결 후 다시 점검해 주세요.",
                        f"skipped vpn_disconnected ({cid})",
                        facts={
                            "skip_reason": "environment",
                            "vpn_gate": "disconnected",
                            "because": "vpn_disconnected",
                        },
                    )
                elif reason == "vpn_mismatch":
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        "연결 상태가 확실하지 않아 이 항목은 실행하지 않았습니다. "
                        "VPN 연결 상태를 다시 확인한 뒤 점검해 주세요.",
                        f"skipped vpn_mismatch ({cid})",
                        facts={
                            "skip_reason": "environment",
                            "vpn_gate": "mismatch",
                            "because": "vpn_mismatch",
                        },
                    )
                else:
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        "앞선 검사 결과 때문에 이 항목은 실행하지 않았습니다.",
                        f"skipped after prerequisite ({cid})",
                        facts={"skip_reason": reason, "because": "prerequisite"},
                    )
                report.results.append(result)
                completed += 1
                if progress_cb:
                    try:
                        progress_cb(completed, total, result.user_label)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            if not fn:
                result = CheckResult(
                    cid,
                    start_label,
                    "skip",
                    "이 항목은 현재 환경에서 실행할 수 없습니다.",
                    "unknown check",
                    facts={"skip_reason": "environment"},
                )
                report.results.append(result)
                completed += 1
                if progress_cb:
                    try:
                        progress_cb(completed, total, result.user_label)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            if log:
                log(f"점검 중 ({idx}/{total}): {start_label}")
            try:
                result = fn(log)
            except Exception as exc:  # noqa: BLE001
                append_diag_event(f"check_error id={cid} err={exc!r}")
                result = CheckResult(
                    cid,
                    start_label,
                    "unknown",
                    "이 항목을 확인하지 못했습니다. 장애로 보지 않으며 다시 점검할 수 있습니다.",
                    str(exc),
                )
            completed += 1
            if progress_cb:
                try:
                    progress_cb(completed, total, result.user_label)
                except Exception:  # noqa: BLE001
                    pass
            report.results.append(result)
            if cid == "vpn_tunnel_state" and symptom_id in _VPN_PREMISED_SYMPTOMS:
                tunnel = str(result.facts.get("tunnel") or "")
                mismatch = str(result.facts.get("mismatch") or "") == "yes"
                user_disc = str(result.facts.get("user_answer") or "") == "disconnected"
                if mismatch:
                    for dep in _VPN_DEST_CHECK_IDS:
                        skip_reasons.setdefault(dep, "vpn_mismatch")
                elif tunnel == "disconnected" or (tunnel == "unknown" and user_disc):
                    for dep in _VPN_DEST_CHECK_IDS:
                        skip_reasons.setdefault(dep, "vpn_disconnected")
            if result.blocks_followup and result.status in ("pc_issue", "skip", "suspect", "unknown", "info"):
                parent_skip = result.facts.get("skip_reason", "")
                child = "optional" if result.status == "skip" and parent_skip == "optional" else "predecessor"
                for dep in _FOLLOWUPS.get(cid, ()):
                    skip_reasons.setdefault(dep, child)
    except Exception as exc:  # noqa: BLE001
        append_diag_event(f"diagnosis_fatal symptom={symptom_id} err={exc!r}")
        report.results.append(
            CheckResult(
                "diagnosis_runtime",
                "진단 실행",
                "unknown",
                "점검 중 오류가 발생해 일부 결과를 확인하지 못했습니다.",
                str(exc),
            )
        )
    finally:
        _COMPONENT_CACHE = None
        clear_destination_cache()

    report.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
    append_diag_event(
        f"diagnosis_finish symptom={symptom_id} cancelled={report.cancelled} "
        f"results={len(report.results)}"
    )
    try:
        from app.judgment import judge

        report.judgment = judge(report)
    except Exception:  # noqa: BLE001
        report.judgment = None
    return report


def save_diagnosis_report(report: DiagnosisReport, log: LogFn | None = None) -> Path:
    from app.collect_session import is_session_active, register_session_file
    from app.paths import diagnosis_results_dir

    # Prefer active session work summary folder so pack ZIP can include it;
    # also mirror a copy into user-facing 진단 결과.
    if is_session_active():
        base = troubleshoot_dir() / "00_Summary"
    else:
        base = diagnosis_results_dir()
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"diagnosis_{report.symptom_id}_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    lines = [
        f"Symptom: {report.symptom_title} ({report.symptom_id})",
        f"Started: {report.started_at}",
        f"Finished: {report.finished_at}",
        f"Headline: {report.headline()}",
        "",
        "===== User-facing =====",
    ]
    for r in report.results:
        lines.append(f"[{r.status}] {r.user_label}: {r.user_detail}")
    lines.append("")
    lines.append("===== Technical =====")
    for r in report.results:
        lines.append(f"[{r.status}] {r.id}: {r.tech_detail}")
    lines.append("")
    lines.append("===== Judgment =====")
    lines.append(f"Cancelled: {report.cancelled}")
    lines.append("Advice:")
    lines.append(report.recommended_fix())
    try:
        from app.judgment import CaseJudgment, judge

        case = report.judgment if isinstance(report.judgment, CaseJudgment) else judge(report)
        if case.suppressed:
            lines.append("Not advised:")
            for aid, why in case.suppressed:
                lines.append(f"- {aid}: {why}")
    except Exception:  # noqa: BLE001
        case = None
    lines.append("Facts:")
    for r in report.results:
        if r.facts:
            lines.append(f"{r.id}: {r.facts}")
    if report.recovery_notes:
        lines.append("")
        lines.append("===== Recovery history =====")
        lines.extend(report.recovery_notes)
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    try:
        register_session_file(path)
    except Exception:  # noqa: BLE001
        pass
    # Mirror into user-facing folder when written under session work
    try:
        if is_session_active():
            mirror = diagnosis_results_dir() / path.name
            if mirror.resolve() != path.resolve():
                mirror.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
    except Exception:  # noqa: BLE001
        pass
    if log:
        log(f"진단 결과 저장: {path}")
    return path


def safe_restart_edge_client(log: LogFn) -> bool:
    log("VPN 프로그램을 종료한 뒤 다시 실행합니다…")
    for name in ("f5fpclientW.exe", "f5fpc.exe", "f5vpn.exe"):
        run_silent(["taskkill", "/F", "/IM", name], timeout=10)
    time.sleep(1)
    if F5_VPN_CLIENT.exists():
        try:
            from app.winproc import popen_silent

            popen_silent([str(F5_VPN_CLIENT)], cwd=str(F5_VPN_CLIENT.parent))
            log("VPN 프로그램을 다시 실행했습니다.")
            return True
        except Exception as exc:  # noqa: BLE001
            log(f"다시 실행 실패: {exc}")
            return False
    log("실행 파일을 찾을 수 없습니다.")
    return False
