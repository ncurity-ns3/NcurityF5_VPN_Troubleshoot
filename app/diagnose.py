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
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

_ORIGINAL_URLOPEN = urlopen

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

    def __post_init__(self) -> None:
        # These texts are only shown and saved. No check reads an address back from them.
        from app.user_info import redact_sensitive_text

        self.user_detail = redact_sensitive_text(self.user_detail)
        self.tech_detail = redact_sensitive_text(self.tech_detail)
        self.evidence = [redact_sensitive_text(line) for line in self.evidence]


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
                "error_message_hint",
            )
            for r in self.results
        )

    def headline(self) -> str:
        if self.cancelled:
            return "점검이 중지되어 결과가 완전하지 않아요"
        if self.has_pc_issue:
            return "확인이 필요한 문제가 있어요"
        if self.has_needs_admin:
            return "담당자 확인이 필요할 수 있어요"
        if self.has_suspect:
            return "추가로 확인할 내용이 있어요"
        if any(str(r.facts.get("post_gate") or "") for r in self.results):
            return "VPN 연결 상태를 확인한 뒤 다시 점검해 주세요"
        if any(str(r.facts.get("state_changed") or "") == "yes" for r in self.results):
            return "점검 도중 VPN 연결 상태가 바뀌었어요"
        if self.has_unknown:
            return "일부 항목을 확인하지 못했어요"
        if self.has_material_skip:
            return "일부 항목은 점검하지 못했어요"
        if self.cancelled:
            return "점검이 중지되었어요"
        return "이번 점검에서는 문제가 확인되지 않았어요"

    def summary(self) -> str:
        for st in ("pc_issue", "needs_admin", "suspect", "unknown"):
            items = self._of(st)
            if items:
                return items[0].user_detail
        skips = [r for r in self._of("skip") if not r.id.endswith("_hint")]
        if skips:
            return (
                f"{skips[0].user_detail} "
                "점검하지 않은 항목이 있어, 문제가 남아 있는지는 아직 알 수 없어요."
            )
        retry = (
            "VPN 연결을 종료한 상태에서 인터넷 사이트가 열리는지 확인해 보고"
            if self.symptom_id == "post_disconnect_net"
            else "문제가 발생했던 작업을 다시 시도해 보고"
        )
        return (
            "이번 점검에서는 문제가 확인되지 않았어요. "
            f"{retry}, 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요."
        )

    def recommended_fix(self) -> str:
        """Advice from the judgment engine. Check fix_hint is not a recommendation."""
        from app.judgment import CaseJudgment, judge

        if self.cancelled:
            return "점검이 중지되어 이번에는 복구 작업을 안내하지 않아요."
        case = self.judgment if isinstance(self.judgment, CaseJudgment) else judge(self)
        if not case.advice:
            return "지금 바로 진행할 수 있는 복구 작업은 없어요."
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
            ev.append(f"확인 내용: {edge.reason}")
    for reg in reg_entries:
        ev.append(f"프로그램 등록: {reg.name.removeprefix('등록: ')}" + (f" ({reg.version})" if reg.version else ""))

    if edge is None or edge.status not in (STATUS_INSTALLED, STATUS_NOT_INSTALLED):
        return CheckResult(
            "install_presence",
            "Edge Client 설치 상태",
            "unknown",
            "VPN 프로그램이 설치되어 있는지 확인하지 못했어요.",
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
                "설치가 완전하지 않을 수 있어요. 아래에 다시 설치 안내가 있으면 확인해 주세요.",
                fix_action="reinstall_edge_client",
                evidence=ev,
                facts={"install_state": "partial"},
            )
        ver_bit = f" (v{edge.version})" if edge.version else ""
        return CheckResult(
            "install_presence",
            "Edge Client 설치 상태",
            "ok",
            f"VPN 프로그램이 설치되어 있어요{ver_bit}.",
            edge.reason,
            evidence=ev,
            facts={"install_state": "installed"},
        )
    return CheckResult(
        "install_presence",
        "Edge Client 설치 상태",
        "pc_issue",
        "VPN 프로그램이 설치되어 있지 않아요.",
        edge.reason,
        "아래에 설치 안내가 있으면 회사에서 받은 설치 파일로 설치해 주세요.",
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
            f"필수 구성 요소가 설치되어 있지 않아요: {', '.join(missing)}.",
            tech,
            "아래에 다시 설치 안내가 있으면 그 방법으로 진행해 주세요.",
            fix_action="reinstall_edge_client",
            evidence=ev,
            facts={"component_gap": "missing"},
        )
    if damaged:
        return CheckResult(
            "component_files",
            "F5 필수 구성 요소",
            "pc_issue",
            f"필수 구성 요소 파일이 손상되어 있어요: {', '.join(damaged)}.",
            tech,
            "아래에 다시 설치 안내가 있으면 그 방법으로 진행해 주세요.",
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
    """List candidates and whether each one meets the install approval policy.

    This check does not select a file. The gate runs again on the selected file.
    """
    from app.edge_install import (
        _authenticode,
        installer_approval_problem,
        installer_search_dir,
        list_installer_candidates,
    )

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
        problem = installer_approval_problem(c.path, signature_status=status, signer=subject)
        signed = f"서명 상태 {status or '확인 불가'}" + (f" ({subject})" if subject else "")
        notes.append(
            f"{c.path.name}: {signed} — "
            + (f"설치에 사용할 수 없음: {problem}" if problem else "승인된 설치 파일")
        )

    tech = "; ".join(notes)
    return CheckResult(
        "installer_signature",
        "설치 파일 확인",
        "ok",
        f"설치 파일 {len(cands)}개를 확인했어요. 승인된 VPN 설치 파일만 설치에 사용할 수 있어요.",
        tech,
        "서명이 없는 회사 설치 파일은 승인된 해시가 등록되어 있어야 사용할 수 있습니다.",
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
                "설치 파일 확인용 인증서",
                "pc_issue",
                f"설치 파일 확인용 인증서는 있지만, 선택한 설치 파일({evidence_target})의 서명 오류가 남아 있어요.",
                tech,
                "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
                evidence=[tech, f"서명 오류 확인: {evidence_target} {getattr(signing, 'status', '')}"],
                facts={
                    "cert_defect": "trust_remains",
                    "evidence_target": evidence_target,
                    "trust_blocks_followup": "yes",
                },
            )
        return CheckResult(
            "cert_sectigo_chain",
            "설치 파일 확인용 인증서",
            "ok",
            "설치 파일 확인용 인증서가 정상적으로 설치되어 있어요.",
            tech,
            evidence=[tech],
        )

    root_unknown = (not root_ok) and (root_m is None or root_u is None)
    ca_unknown = (not ca_ok) and (ca_m is None or ca_u is None)
    if root_unknown or ca_unknown:
        return CheckResult(
            "cert_sectigo_chain",
            "설치 파일 확인용 인증서",
            "unknown",
            "설치 파일 확인용 인증서가 설치되어 있는지 확인하지 못했어요.",
            tech,
            "잠시 후 다시 점검해 주세요.",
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
            "설치 파일 확인용 인증서",
            "pc_issue",
            f"선택한 설치 파일({evidence_target})을 확인하는 데 필요한 인증서가 없어요. ({', '.join(missing)})",
            tech,
            "아래에 인증서 설치 안내가 있으면 진행한 뒤 설치를 다시 시도해 주세요.",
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
            "설치 파일 확인용 인증서",
            "suspect",
            "설치 파일에 서명 오류가 있어요. 인증서가 없어서 생긴 오류인지는 확인되지 않았어요.",
            tech,
            "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            fix_action="collect_logs",
            evidence=[tech, f"서명 분류: {getattr(signing, 'kind', '')}", f"상태: {getattr(signing, 'status', '')}"],
            facts={"cert_defect": "insufficient", "evidence_target": evidence_target},
        )

    # No evidence that Sectigo code-signing cert is actually needed -> informational only (NOT pc_issue)
    return CheckResult(
        "cert_sectigo_chain",
        "설치 파일 확인용 인증서",
        "info",
        f"설치 파일 확인용 인증서({', '.join(missing)})는 없지만, 설치 파일의 서명 오류는 확인되지 않았어요. "
        "이 인증서는 VPN 로그인과는 관련이 없어요.",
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
            "Windows 설치 기능이 사용 안 함으로 설정되어 있어요.",
            out.splitlines()[0] if out else f"exit={code}",
            "고객사 정책으로 비활성화된 경우 담당자에게 확인해 주세요.",
            facts={"installer_service": "disabled"},
        )
    if visible:
        return CheckResult(
            "windows_installer",
            "Windows 설치 기능",
            "ok",
            "Windows 설치 기능은 사용 가능한 상태입니다.",
            out.splitlines()[0] if out else f"exit={code}",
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
            "진행 중인 설치가 끝난 뒤 다시 점검해 주세요.",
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
            "PC를 다시 시작한 뒤 설치 상태를 다시 점검해 주세요.",
            evidence=f5_paths[:5],
            facts={"reboot_block": "f5"},
        )
    if other:
        return CheckResult(
            "install_reboot_wait",
            "재부팅 대기",
            "info",
            f"F5와 관련 없는 재부팅 대기가 {other}건 있어요. 이번 F5 설치와는 관련이 없어 보여요.",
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
            "설치 저장 공간",
            "pc_issue",
            "설치에 사용하는 임시 폴더에 파일을 저장할 수 없어요.",
            detail,
            "저장 공간과 폴더 사용 권한을 확인한 뒤 다시 점검해 주세요.",
            evidence=[detail],
            facts={"storage_block": "temp"},
        )
    if kind == "disk":
        return CheckResult(
            "install_storage",
            "설치 저장 공간",
            "pc_issue",
            "시스템 디스크 여유 공간이 2GB 미만입니다.",
            detail,
            "사용하지 않는 파일을 정리해 저장 공간을 확보한 뒤 다시 점검해 주세요. VPN 설치 파일은 지우지 마세요.",
            evidence=[detail],
            facts={"storage_block": "disk"},
        )
    if kind == "unknown":
        return CheckResult(
            "install_storage",
            "설치 저장 공간",
            "unknown",
            "디스크 또는 TEMP 상태를 확인하지 못했습니다.",
            detail,
            facts={"storage_block": "unknown"},
        )
    return CheckResult(
        "install_storage",
        "설치 저장 공간",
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
            "설치 실패 기록",
            "unknown",
            "설치 실패 기록을 확인하지 못했어요.",
            body[:300],
            facts={"msi_related": "unknown"},
        )
    judged = classify_install_events(body, current_issue_time())
    if judged.f5_errors:
        return CheckResult(
            "msi_product_events",
            "설치 실패 기록",
            "pc_issue",
            "문제가 생긴 시각에 VPN 설치가 실패한 기록이 있어요.",
            judged.f5_errors[0],
            "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            fix_action="collect_logs",
            evidence=judged.f5_errors[:3],
            facts={"msi_related": "f5", "evidence_target": "MsiInstaller"},
        )
    if not judged.time_known and judged.untimed:
        return CheckResult(
            "msi_product_events",
            "설치 실패 기록",
            "info",
            "F5 설치 기록이 있지만, 문제가 생긴 시각을 알 수 없어 이번 문제와 관련 있는지는 확인하지 못했어요.",
            f"untimed={judged.untimed}, unrelated={judged.unrelated}",
            facts={"msi_related": "untimed"},
        )
    return CheckResult(
        "msi_product_events",
        "설치 실패 기록",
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
            "기술지원 자료를 저장해 회사의 보안 담당자에게 전달해 주세요.",
            evidence=[judged.block_evidence],
            facts={"security_block": "yes", "evidence_target": target},
        )
    if judged.untimed and current_issue_time() is None:
        return CheckResult(
            "security_install_block",
            "보안 정책의 설치 차단",
            "info",
            "이전에 보안 프로그램이 설치를 막은 기록이 있어요. 문제가 생긴 시각을 몰라서 이번 문제와 관련 있는지는 확인하지 못했어요.",
            f"untimed={judged.untimed}",
            facts={"security_block": "no"},
        )
    return CheckResult(
        "security_install_block",
        "보안 정책의 설치 차단",
        "info",
        "보안 프로그램이 설치를 막았다는 기록은 확인되지 않았어요.",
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
            if "approval=rejected" in (verified.details or []):
                kind = "unapproved"
            else:
                kind = "denied" if "접근" in verified.reason else "corrupt"
            return kind, verified.reason or kind, None
        status, signer, chain = signature_fields(list(verified.details or []))
        judgment = classify_signature(status, signer=signer, chain=chain, path_name=path.name)
        return "ok", "", judgment

    if pending is not None:
        kind, reason, judgment = _one(pending)
        if kind in ("corrupt", "denied", "unapproved"):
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
                "다른 설치 파일을 선택해 다시 시도할 수 있어요.",
                evidence=[f"{pending.name}: {judgment.kind}"],
                facts={
                    "installer_file": "trust",
                    "evidence_target": pending.name,
                    "trust_blocks_followup": "yes",
                    "installer_scope": "selected",
                },
            )
        note = "서명은 없지만 승인된 해시와 일치하는 설치 파일이에요." if judgment and judgment.kind == "unsigned" else "선택한 설치 파일을 열 수 있어요."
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
            "이 프로그램 옆에 설치 파일이 없어 설치 파일은 확인하지 않았어요.",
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
            notes.append(f"{path.name}: 외부 서명 없음 — 승인된 해시와 일치")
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
            note = f" 이전에 실행이 막힌 기록이 있어요. {judged.block_evidence}"
        elif judged.crash_modules:
            note = f" 이전에 프로그램이 종료된 기록이 있어요. ({judged.crash_modules[0]})"
        return CheckResult(
            "app_launch_crash",
            "실행 직후 종료",
            "ok" if not note else "info",
            "VPN 프로그램이 지금 실행 중이에요." + note,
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
            "기술지원 자료를 저장해 회사의 보안 담당자에게 전달해 주세요.",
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
            "VPN 프로그램이 지금 실행 중이지 않아요. 실행 직후 종료된 기록은 없어요.",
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
        f"이전 설치에서 남은 항목이 있어요: {note}.",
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
    abnormal_services: list[str] = []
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
            abnormal_services.append("F5 Networks Component Installer")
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
        "abnormal_services": ",".join(abnormal_services),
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
            abnormal_services.append(svc_name)

    svc_facts["abnormal_services"] = ",".join(abnormal_services)
    tech = "; ".join(ev)
    if fail_list:
        return CheckResult(
            "f5_services",
            "F5 서비스",
            "pc_issue",
            "VPN 프로그램이 사용하는 Windows 서비스가 정상적으로 실행되지 않고 있어요.",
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
            "VPN 프로그램이 사용하는 일부 Windows 서비스가 실행되고 있지 않아요.",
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
            f"VPN 연결에 필요한 Windows 기능이 사용 안 함으로 설정되어 있어요: {', '.join(disabled)}",
            tech,
            "이 설정은 회사 정책일 수 있어요. 기술지원 자료를 저장해 담당자에게 확인해 주세요.",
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
            facts={
                "service_presence": "installed",
                "start_type": "auto",
                "runtime": "stopped",
                "abnormal_services": ",".join(stopped_auto),
            },
        )
    if pending:
        return CheckResult(
            "os_vpn_services",
            "Windows VPN 서비스",
            "suspect",
            f"Windows VPN 서비스가 전환/일시중지 상태입니다: {', '.join(pending)}",
            tech,
            "잠시 후 다시 점검해 주세요. 같은 상태가 계속되면 PC를 다시 시작한 뒤 확인해 주세요.",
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
    detail = getattr(_vpn_adapter_ok, "last_evidence", None)
    if callable(detail):
        recorded = detail()
        if recorded and getattr(_vpn_adapter_ok, "last_result", lambda: None)() == (ok, status):
            ev = recorded
    if ok and "disconnected" in status.lower():
        from app.vpn_monitor import probe_vpn_tunnel_state

        tunnel, tunnel_ev = probe_vpn_tunnel_state()
        ev.extend(tunnel_ev)
        if tunnel == "connected":
            return CheckResult(
                "vpn_adapter",
                "VPN 어댑터 설치",
                "info",
                "VPN은 연결되어 있는데, VPN 어댑터는 연결 끊김으로 표시돼요. "
                "이 표시만으로 어댑터를 다시 설치할 필요는 없어요.",
                tech + f", tunnel={tunnel}",
                evidence=ev,
                facts={"adapter_state": "present", "link_display": "disconnected_while_tunnel"},
            )
        return CheckResult(
            "vpn_adapter",
            "VPN 어댑터 설치",
            "info",
            "VPN 어댑터는 설치되어 있고, 지금은 연결 끊김으로 표시돼요.",
            tech + f", tunnel={tunnel}",
            evidence=ev,
            facts={"adapter_state": "present", "link_display": "disconnected"},
        )
    if ok:
        return CheckResult(
            "vpn_adapter",
            "VPN 어댑터 설치",
            "ok",
            "VPN 어댑터가 설치되어 있어요.",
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
            "VPN 연결에 사용하는 어댑터가 없거나 정상 상태가 아니에요.",
            tech,
            "아래에 다시 설치 안내가 있으면 그 방법으로 진행해 주세요. 문제가 계속되면 기술지원 자료를 저장해 주세요.",
        fix_action="reinstall_edge_client",
        evidence=ev,
        facts={"adapter_state": "missing"},
    )


def check_internet_basic(_log: LogFn | None = None) -> CheckResult:
    code, out = _run(["ping", "-n", "2", "-w", "2000", "8.8.8.8"], timeout=10)
    ok = code == 0 and ("TTL=" in out or "ttl=" in out)
    tech = out.strip().splitlines()[-1] if out.strip() else f"exit={code}"
    if ok:
        return CheckResult(
            "internet_basic",
            "외부 네트워크 응답",
            "ok",
            "외부 네트워크로 기본 응답이 확인되었어요. 인터넷 사이트가 실제로 열리는지는 따로 확인해야 해요.",
            tech,
            evidence=[tech],
            facts={"icmp": "ok"},
        )
    return CheckResult(
        "internet_basic",
        "외부 네트워크 응답",
        "suspect",
            "외부 주소의 Ping 응답이 없어요. Ping 응답이 없는 것만으로 인터넷 장애라고 볼 수는 없어요. "
            "방화벽이 이 응답을 막는 경우도 있어요.",
        tech,
        "다른 인터넷 연결 결과도 함께 확인해 주세요. 네트워크를 초기화하지 마세요.",
        evidence=[tech],
        facts={"icmp": "fail", "icmp_only": "yes"},
    )


def check_proxy_settings(_log: LogFn | None = None) -> CheckResult:
    import winreg

    enabled = False
    server = ""
    value_errors: list[str] = []

    def _read_value(key, name: str):
        try:
            return winreg.QueryValueEx(key, name)[0], ""
        except FileNotFoundError:
            return None, "missing"
        except OSError as exc:
            return None, str(exc) or type(exc).__name__

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled_value, enabled_err = _read_value(key, "ProxyEnable")
            server_value, server_err = _read_value(key, "ProxyServer")
            if enabled_err and enabled_err != "missing":
                value_errors.append(f"ProxyEnable: {enabled_err}")
            if server_err and server_err != "missing":
                value_errors.append(f"ProxyServer: {server_err}")
            enabled = bool(enabled_value)
            server = str(server_value or "")
    except OSError as exc:
        return CheckResult(
            "proxy_settings",
            "프록시 설정",
            "unknown",
            "프록시 설정을 확인하지 못했습니다.",
            str(exc),
        )
    from app.user_info import redact_sensitive_text

    server = redact_sensitive_text(server)
    tech = f"ProxyEnable={enabled}, ProxyServer={server or '(none)'}"
    code, winhttp = _run(["netsh", "winhttp", "show", "proxy"], timeout=8)
    winhttp = redact_sensitive_text(winhttp)
    tech += f" | winhttp: {winhttp.strip()[:120]}"
    if value_errors or code != 0:
        reasons = list(value_errors)
        if code != 0:
            reasons.append(f"WinHTTP 조회 실패(exit={code})")
        return CheckResult(
            "proxy_settings",
            "프록시 설정",
            "unknown",
            "프록시 설정의 일부를 확인하지 못했어요. 확인하지 못한 항목을 정상으로 보지 않아요.",
            tech + " | " + "; ".join(reasons),
            facts={"proxy_query": "failed"},
        )
    if enabled and server:
        return CheckResult(
            "proxy_settings",
            "프록시 설정",
            "info",
            "프록시가 켜져 있어요. 회사 설정으로 켜져 있을 수 있어요.",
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
            "네트워크 연결 경로를 확인하지 못했어요. 잠시 후 다시 점검해 주세요.",
            tech,
            facts={"route_state": "unknown", "query_failed": "yes"},
        )
    if mode == "missing":
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "인터넷으로 나가는 네트워크 경로가 보이지 않아요. 네트워크 설정을 직접 바꾸지 마세요.",
            tech,
            facts={"route_state": "missing", "tunnel_mode": "missing", "tunnel_state": tunnel},
        )
    if mode == "leftover" or (leftover_confirmed and tunnel == "disconnected"):
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "VPN을 종료한 뒤에도 VPN 쪽 네트워크 경로가 남아 있어요. "
            "경로를 직접 삭제하지 말고, 문제가 계속되면 기술지원 자료를 저장해 주세요.",
            tech,
            facts={"route_state": "leftover", "tunnel_mode": "full", "tunnel_state": tunnel},
        )
    if tunnel == "disconnected" and mode in ("full", "split") and "vpn_ips=" in tech and "vpn_ips=[]" not in tech:
        return CheckResult(
            "routing_default",
            "기본 경로",
            "suspect",
            "VPN은 끊긴 상태인데 VPN 쪽 경로가 남아 있는 것으로 보여요. "
            "경로를 직접 삭제하지 말고, 문제가 계속되면 기술지원 자료를 저장해 주세요.",
            tech,
            facts={"route_state": "possible_residual", "tunnel_mode": mode, "tunnel_state": tunnel},
        )
    if mode == "full":
        return CheckResult(
            "routing_default",
            "기본 경로",
            "info",
            "인터넷 통신이 VPN을 지나가도록 설정된 경로가 보여요. "
            "회사 설정일 수 있으니 네트워크 설정을 직접 바꾸지 마세요.",
            tech,
            facts={"route_state": "present", "tunnel_mode": "full", "tunnel_state": tunnel},
        )
    label = "Split Tunnel" if mode == "split" else "기존 네트워크"
    return CheckResult(
        "routing_default",
        "기본 경로",
        "ok",
        "네트워크 연결 경로가 확인되었어요.",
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
    from app.resolve import split_host_port

    host, port = split_host_port(host)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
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
            f"VPN 서버 주소({host})를 찾지 못했어요. 이름 조회 실패만으로 이름 조회 설정에 문제가 있다고 볼 수는 없어요.",
            str(exc),
            "VPN 접속 주소가 맞는지 확인해 주세요. 네트워크 초기화는 하지 마세요.",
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
    if "expired" in low or "만료" in low:
        return "expired"
    if "timed out" in low or "timeout" in low or "시간 초과" in low:
        return "timeout"
    if any(token in low for token in ("connection reset", "closed", "eof", "연결이 끊")):
        return "connection_closed"
    if any(token in low for token in ("handshake", "핸드셰이크")) and "certificate" not in low and "인증서" not in low:
        return "handshake"
    if any(
        token in low
        for token in (
            "certificate verify failed",
            "certificate_verify_failed",
            "unable to get local issuer",
            "self signed",
            "self-signed",
            "untrusted",
            "인증서 검증",
        )
    ):
        return "verify_failed"
    return "unconfirmed"


def _server_tls_detail(cause: str) -> str:
    if cause == "inspection":
        return (
            "VPN 서버와의 보안 연결 중에 다른 보안 장비가 통신을 확인하는 흔적이 있어요. "
            "보안 프로그램을 끄지 말고, 문제가 계속되면 기술지원 자료를 저장해 주세요."
        )
    if cause == "hostname":
        return (
            "VPN 서버 인증서에 표시된 이름이 입력한 접속 주소와 달라요. "
            "VPN 접속 주소가 맞는지 확인해 주세요."
        )
    if cause == "expired":
        return "VPN 서버가 제시한 인증서의 유효 기간이 지난 것으로 확인됐어요."
    if cause == "timeout":
        return (
            "VPN 서버와의 보안 연결이 제한 시간 안에 끝나지 않았어요. "
            "시간 초과만으로 인증서 문제라고 확인할 수는 없어요."
        )
    if cause == "connection_closed":
        return (
            "VPN 서버와의 보안 연결이 중간에 종료됐어요. "
            "연결 종료만으로 인증서 문제라고 확인할 수는 없어요."
        )
    if cause == "handshake":
        return (
            "VPN 서버와 보안 연결을 맺는 과정에서 실패했어요. "
            "이 결과만으로 인증서 문제라고 확인할 수는 없어요."
        )
    if cause == "unconfirmed":
        return (
            "VPN 서버와의 보안 연결을 확인하지 못했어요. "
            "실패 원인과 인증서 문제 여부는 이 결과만으로 확인되지 않았어요."
        )
    return (
        "VPN 서버의 인증서를 확인하지 못했어요. 서버 쪽 인증서 문제일 수 있어요."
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
        "VPN 서버 웹 접속",
        "suspect",
        _server_tls_detail(cause),
        f"tls_cause={cause}",
        "기술지원 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요.",
        facts={"https_stage": "tls", "tls_cause": cause, "cert_scope": "server_tls"},
    )


def _https_connect_result(exc: BaseException) -> CheckResult:
    return CheckResult(
        "https_vpn",
        "VPN 서버 웹 접속",
        "suspect",
        "VPN 서버의 웹 응답을 받지 못했어요.",
        type(exc).__name__,
        "입력한 VPN 주소와 인터넷 연결을 확인해 주세요. 문제가 계속되면 담당자에게 문의해 주세요.",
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
            "VPN 접속 주소가 없어 서버의 웹 접속은 확인하지 않았어요.",
            "",
            facts={"skip_reason": "input_missing"},
        )
    from app.resolve import split_host_port

    request_host, request_port = split_host_port(host)
    url = f"https://{request_host}/" if request_port in (0, 443) else f"https://{request_host}:{request_port}/"
    try:
        ctx = ssl.create_default_context()
        req = Request(url, method="GET")
        if urlopen is not _ORIGINAL_URLOPEN:
            # Existing tests and fault simulation replace diagnose.urlopen with one response.
            response_cm = urlopen(req, timeout=10, context=ctx)
        else:
            from urllib.request import HTTPSHandler, build_opener

            from app.dest_test import NoRedirect

            opener = build_opener(NoRedirect, HTTPSHandler(context=ctx))
            response_cm = opener.open(req, timeout=10)
        with response_cm as resp:  # noqa: S310
            code = int(getattr(resp, "status", 200) or 200)
            final = url
    except HTTPError as exc:
        code = int(exc.code)
        if code in (301, 302, 303, 307, 308):
            return CheckResult(
                "https_vpn",
                "VPN 서버 웹 접속",
                "ok",
                "VPN 접속 주소에서 서버 응답을 받았어요. 이 응답은 사용자 인증 성공이나 VPN 터널 연결 성공을 의미하지 않아요.",
                f"GET {url} -> HTTP {code} (리다이렉트)",
                facts={
                    "https_stage": "redirect",
                    "http_code": str(code),
                    "server_response": "yes",
                    "auth_success": "unconfirmed",
                    "tunnel_success": "unconfirmed",
                },
            )
        if code >= 400:
            return CheckResult(
                "https_vpn",
                "VPN 서버 웹 접속",
                "suspect",
                f"VPN 접속 주소가 HTTP {code}로 응답했어요. 응답을 받았다는 사실만으로 로그인이나 서비스 이용이 가능하다고 확인할 수 없어요. "
                "이 응답만으로 PC 설정 문제라고 판단하지 않아요.",
                f"GET {url} -> HTTP {code}",
                "문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
                facts={"https_stage": "http_error", "http_code": str(code), "cert_scope": "server_tls"},
            )
        return CheckResult(
            "https_vpn",
            "VPN 서버 웹 접속",
            "info",
            f"VPN 접속 주소에서 웹 응답을 받았어요. (HTTP {code}) 로그인과 VPN 연결 여부는 이 검사로 확인할 수 없어요.",
            f"GET {url} -> HTTP {code}",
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
            "VPN 서버 웹 접속",
            "unknown",
            "VPN 서버의 보안 연결 응답을 확인하지 못했어요. 잠시 후 다시 점검해 주세요.",
            type(exc).__name__,
            facts={"https_stage": "unknown"},
        )
    if code in (301, 302, 303, 307, 308):
        return CheckResult(
            "https_vpn",
            "VPN 서버 웹 접속",
            "ok",
            "VPN 접속 주소에서 서버 응답을 받았어요. 이 응답은 사용자 인증 성공이나 VPN 터널 연결 성공을 의미하지 않아요.",
            f"GET {url} -> HTTP {code} (리다이렉트)",
            facts={
                "https_stage": "redirect",
                "http_code": str(code),
                "server_response": "yes",
                "auth_success": "unconfirmed",
                "tunnel_success": "unconfirmed",
            },
        )
    if 200 <= code < 400:
        return CheckResult(
            "https_vpn",
            "VPN 서버 보안 연결",
            "ok",
            "VPN 접속 주소에서 서버 응답을 받았어요. 이 응답만으로 사용자 인증이나 VPN 터널 연결이 성공했다고 볼 수는 없어요.",
            f"GET {url} -> {code}",
            facts={
                "https_stage": "http",
                "http_code": str(code),
                "server_response": "yes",
                "auth_success": "unconfirmed",
                "tunnel_success": "unconfirmed",
            },
        )
    return CheckResult(
        "https_vpn",
        "VPN 서버 웹 접속",
        "info",
        f"VPN 서버가 응답했어요. (HTTP {code}) 서버까지 연결은 되었어요.",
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
            "인터넷 사이트 주소를 찾지 못했어요. 회사의 인터넷 제한이나 네트워크 차단일 수 있어요.",
            str(exc),
            "주소 조회 설정이나 네트워크 설정은 직접 바꾸지 마세요. 문제가 계속되면 기술지원 자료를 저장해 주세요.",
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
    from app.user_info import redact_address

    ctx = get_diag_context()
    if host:
        return CheckResult(
            "internal_target_user",
            "업무 시스템 주소",
            "ok",
            f"입력한 점검 대상: {host}:{port}",
            redact_address(ctx.internal_target) or f"{host}:{port}",
        )
    # Empty / unknown — not an input failure; destination simply not verified
    detail = (
        "업무 시스템 주소를 입력하지 않아 해당 시스템으로의 연결은 확인하지 않았어요. "
        "주소를 입력한 뒤 다시 점검할 수 있어요."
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
            "업무 시스템 주소를 입력하지 않아 주소 조회는 확인하지 않았어요.",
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
        f"업무 시스템 주소({host})를 찾지 못했어요. 주소가 맞는지 확인해 주세요.",
        result.dns_detail,
        "아래에 주소 조회 정보 정리 안내가 있으면 진행해 주세요. 문제가 계속되면 기술지원 자료를 저장해 주세요.",
        blocks_followup=True,
        evidence=[result.dns_detail],
        facts={"dns_cause": "lookup_failed", "cache_corrupt": "no", "access_stage": "dns"},
    )


def check_tcp_user_target(_log: LogFn | None = None) -> CheckResult:
    host, port, _https, _unk = _user_target()
    if not host:
        return CheckResult(
            "tcp_user_target",
            "업무 시스템 연결",
            "skip",
            "업무 시스템 주소를 입력하지 않아 해당 시스템으로의 연결은 확인하지 않았어요.",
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
        "tunnel": "이 주소로 가는 연결은 VPN을 통해 이루어져요.",
        "physical": "이 주소로 가는 연결은 VPN이 아닌 일반 네트워크를 통해 이루어져요.",
        "missing": "이 주소로 가는 연결 경로가 보이지 않아요.",
    }.get(path, "이 주소로 가는 연결 경로를 확인하지 못했어요.")
    if result.tcp_ok:
        return CheckResult(
            "tcp_user_target",
            "업무 시스템 연결",
            "ok",
            f"업무 시스템에 연결되었어요. ({host}:{port}) {path_note}",
            f"{result.tcp_detail}\n{path_tech}",
            evidence=[result.tcp_detail, path_note],
            facts={"path": path or "unknown", "path_ok": "yes"},
        )
    facts = {"access_stage": "tcp", "path": path or "unknown"}
    if path in ("missing", "physical") and _mode in ("split", "full"):
        facts["route_gap"] = "missing" if path == "missing" else "physical"
    return CheckResult(
        "tcp_user_target",
        "업무 시스템 연결",
        "suspect",
        f"업무 시스템에 연결하지 못했어요. ({host}:{port}) {path_note} "
        "접속 권한, 방화벽 또는 서버 상태 문제일 수 있어요.",
        result.tcp_detail,
        "경로를 직접 바꾸지 마세요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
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
            "서버에 연결되지 않아 서비스 응답은 확인하지 않았어요.",
            result.tcp_detail,
            facts={"access_stage": "tcp"},
        )
    if protocol == "https" and result.tls_ok is False and "실행 안 함" not in (result.tls_detail or ""):
        return CheckResult(
            "https_user_target",
            label,
            "suspect",
            "보안 연결을 확인하지 못했어요. 서버 인증서나 중간 장비 문제일 수 있어요.",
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


_AUTH_RULES = (
    (("otp", "one-time", "일회용", "mfa", "인증번호", "인증 코드"), "otp"),
    (("saml", "sso", "단일 로그인"), "saml"),
    (("계정 잠", "잠겼", "account lock", "locked out", "계정 제한", "비활성화된 계정"), "account"),
    (("endpoint inspection", "보안 검사", "access policy", "정책에 의해", "허용되지 않"), "policy"),
    (("비밀번호", "password", "credential", "자격 증명", "아이디", "사용자 이름"), "credential"),
)


def _auth_kind(text: str) -> str:
    low = text.lower()
    for keys, kind in _AUTH_RULES:
        if any(key in low or key in text for key in keys):
            return kind
    return ""


def _drop_field_names(text: str) -> str:
    """Remove masked fields before a message is classified.

    "error 619 password=(숨김)" names a field but does not say that a login failed.
    The name is kept only when the message itself says so: "invalid password (숨김)",
    "OTP=(숨김) 인증 실패", or a login failure on a line with one kind of field.
    """
    import re

    from app.user_info import _SECRET_WORD_KO

    quote = r"""(?:["'\\]|&quot;)*"""
    word = rf"(?:{_SECRET_WORD_KO}|password|passwd|pwd|pw|otp)"
    field = re.compile(
        r"(?i)<([\w-]{1,64})(?:\s[^<>]*)?>\(숨김\)</\1\s*>"
        rf"|{quote}(?<![\w-])(?:{word}(?:는|은)?|[\w-]{{1,64}}){quote}[ \t]*[:=][ \t]*{quote}\(숨김\){quote}"
        rf"|(?<![\w-]){word}(?:는|은|가|이|를|을)?[ \t]*(?:is[ \t]+)?\(숨김\)"
        r"|(?:아이디|사용자[ \t]?이름)[ \t]*[:=][ \t]*[\w.@\\-]*[A-Za-z0-9][\w.@\\-]*"
    )
    wrong_before = re.compile(r"(?i)(?:invalid|incorrect|wrong|expired|잘못된|틀린|만료된)[ \t]*$")
    wrong_after = re.compile(
        r"(?i)[ \t]*(?:이|가|은|는)?[ \t]*(?:"
        r"(?:is|was|has)[ \t]+(?:been[ \t]+)?(?:invalid|incorrect|wrong|expired|rejected|denied|not[ \t])"
        r"|(?:invalid|incorrect|wrong|expired|rejected|failed)(?=[ \t]*(?:[.,;!)\r\n]|$))"
        r"|올바르지|일치하지|맞지|틀렸|틀림|만료(?!된)|거부|잘못[ \t]?(?:입력|되었|됐))"
    )
    # "OTP (숨김) 인증 실패" is one sentence. "OTP=(숨김) password=(숨김) 인증 실패" is a list.
    then_failed = re.compile(
        r"(?i)[ \t]*(?:인증(?!서)|검증)(?:에|이)?[ \t]*(?:실패|거부)"
        r"|[ \t]*(?:authentication|verification)[ \t]+(?:has[ \t]+)?fail"
    )
    login_failed = re.compile(
        r"(?i)(?:인증(?!서)|로그인|로그온)[^\r\n]{0,8}(?:실패|거부)"
        r"|\b(?:authentication|verification|login|logon|sign-?in)\b[^\r\n]{0,12}\b(?:fail|denied|rejected)"
        r"|\bfailed to (?:log ?[io]n|sign ?in|authenticate)\b"
    )

    def _replace(match: re.Match[str]) -> str:
        before = match.string[max(0, match.start() - 24) : match.start()]
        if wrong_before.search(before) or wrong_after.match(match.string, match.end()):
            return match.group(0)
        if not re.search("[:=<]", match.group(0)) and then_failed.match(match.string, match.end()):
            return match.group(0)
        return " "

    lines = []
    for line in text.splitlines():
        rest = field.sub(_replace, line)
        if rest != line and login_failed.search(rest) and not _auth_kind(rest):
            kinds = {_auth_kind(match.group(0)) for match in field.finditer(line)} - {""}
            if len(kinds) == 1:
                rest = line
        lines.append(rest)
    return "\n".join(lines)


def _auth_category(text: str) -> str:
    """Classify one record. A keyword without a failure phrase is not an auth error."""
    import re

    raw = _drop_field_names(text or "")
    low = raw.lower()
    if re.search(r"\b(succeeded|success|successful|passed)\b", low) and not re.search(
        r"\b(failed|failure|denied|invalid)\b", low
    ):
        return ""
    if re.search(r"\berror\s*=\s*0\b", low) and not re.search(r"\b(failed|failure|denied)\b", low):
        return ""
    if not _failure_phrase(raw):
        return ""
    return _auth_kind(raw)


def _auth_from_logs(excerpt: str) -> str:
    """Auth failure only when the keyword, the failure, and the time are on one line."""
    for line in (excerpt or "").splitlines():
        kind = _auth_category(line)
        if kind and _line_matches_issue(line):
            return kind
    return ""


def _disconnect_from_logs(excerpt: str) -> str:
    """physical, session, or tunnel — only from the line that also has the issue time."""
    import re

    for line in (excerpt or "").splitlines():
        if not _line_matches_issue(line):
            continue
        low = line.lower()
        if any(token in low or token in line for token in ("link down", "media disconnect", "물리", "cable unplugged")):
            return "physical"
        if re.search(r"\b(configured|configuration|setting)\b", low):
            continue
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
    "otp": "OTP 또는 추가 인증에 실패한 것으로 보여요. 비밀번호와 OTP는 이 프로그램에 입력하지 마세요.",
    "saml": "회사 통합 로그인 인증에 문제가 있는 것으로 보여요. 담당자에게 확인해 주세요.",
    "account": "계정이 잠겼거나 사용이 제한된 것으로 보여요. 담당자에게 계정 상태를 확인해 주세요.",
    "policy": "회사의 접속 정책으로 연결이 제한된 것으로 보여요. 담당자에게 확인해 주세요.",
    "credential": "아이디 또는 비밀번호가 맞지 않는 것으로 보여요. 비밀번호는 이 프로그램에 입력하지 마세요.",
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
        "로그인 화면 이후 아이디, 비밀번호 또는 OTP 인증이 되지 않는 경우예요. "
        "계정과 인증 상태는 담당자 확인이 필요해요.",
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
            "PC 보안 검사 구성 (참고)",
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
            "PC 보안 검사 구성 (참고)",
            "info",
            "Endpoint Security 또는 OPSWAT 상태를 확인하지 못했습니다. 선택 구성일 수 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if (ep and ep.status == STATUS_NOT_INSTALLED) or (op and op.status == STATUS_NOT_INSTALLED):
        return CheckResult(
            "endpoint_inspect_hint",
            "PC 보안 검사 구성 (참고)",
            "info",
            "보안 검사 구성 요소가 확인되지 않아요. 회사 설치 구성에 따라 없을 수 있어요.",
            "; ".join(ev),
            "보안 검사 실패 화면이 있다면 로그를 저장해 담당자에게 확인해 주세요.",
            evidence=ev,
        )
    return CheckResult(
        "endpoint_inspect_hint",
        "PC 보안 검사 구성 (참고)",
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
            "브라우저 접속 구성 (참고)",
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
            "브라우저 접속 구성 (참고)",
            "info",
            "Browser Helper 구성 요소가 설치되어 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if bh and bh.status == STATUS_UNKNOWN:
        return CheckResult(
            "browser_helper_hint",
            "브라우저 접속 구성 (참고)",
            "info",
            "전용 Browser Helper(F5NetworksSSO.exe)는 미확인입니다. Edge Client 단독 환경에서는 정상일 수 있습니다.",
            "; ".join(ev),
            evidence=ev,
        )
    if bc and bc.status == STATUS_INSTALLED:
        return CheckResult(
            "browser_helper_hint",
            "브라우저 접속 구성 (참고)",
            "info",
            "브라우저용 추가 구성은 없지만 기본 구성은 설치되어 있어요.",
            "; ".join(ev),
            evidence=ev,
        )
    return CheckResult(
        "browser_helper_hint",
        "브라우저 접속 구성 (참고)",
        "info",
        "브라우저용 추가 구성이 확인되지 않아요. 모든 환경에 필요한 구성은 아니에요.",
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
            "문제가 생긴 시각에 인터넷 연결 자체가 끊긴 기록이 있어요.",
            "disconnect_cause=physical",
            "유선 또는 Wi-Fi 연결을 확인해 주세요.",
            evidence=evidence,
            facts={"disconnect_cause": "physical", "tunnel_state": tunnel},
        )
    if cause == "session":
        return CheckResult(
            "reconnect_hint",
            "재접속 안내 (참고)",
            "needs_admin",
            "문제가 생긴 시각에 사용 시간 제한 또는 서버 종료 기록이 있어요. 담당자 확인이 필요해요.",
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
            "문제가 생긴 시각에 VPN 연결이 끊긴 기록이 있어요.",
            "disconnect_cause=tunnel",
            "연결이 계속 끊기면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            evidence=evidence,
            facts={"disconnect_cause": "tunnel", "log_related": "yes", "tunnel_state": tunnel},
        )
    return CheckResult(
        "reconnect_hint",
        "재접속 안내 (참고)",
        "info",
        "지금 연결 상태만으로는 반복해서 끊기는 이유를 알 수 없어요. "
        "연결 상태를 추가로 점검하면 끊기는 시점을 기록할 수 있어요.",
        f"tunnel={tunnel}",
        evidence=evidence,
        facts={"disconnect_cause": "", "tunnel_state": tunnel},
    )


def check_update_fail_hint(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "update_fail_hint",
        "업데이트 안내 (참고)",
        "info",
        "업데이트가 되지 않는 경우예요. 위의 설치 상태 점검 결과를 확인해 주세요.",
        "component mix / installer loop — reference guidance",
    )


def check_post_disconnect_net_hint(_log: LogFn | None = None) -> CheckResult:
    from app.vpn_monitor import probe_vpn_tunnel_state

    tunnel, _evidence = probe_vpn_tunnel_state()
    return CheckResult(
        "post_disconnect_net_hint",
        "VPN 종료 후 복구 안내 (참고)",
        "info",
        (
            "VPN이 연결된 상태에서는 VPN 종료 후 인터넷 문제를 판단하지 않아요."
            if tunnel == "connected"
            else "VPN을 종료한 뒤 인터넷이 되지 않는 문제예요. "
            "네트워크 설정을 직접 바꾸지 말고, 문제가 계속되면 기술지원 자료를 저장해 주세요."
        ),
        f"tunnel={tunnel}",
        facts={"tunnel_state": tunnel},
    )


def check_session_admin_hint(_log: LogFn | None = None) -> CheckResult:
    if _disconnect_from_logs(read_client_log_excerpt()) == "session":
        return CheckResult(
            "session_admin_hint",
            "서버 세션 종료 안내 (참고)",
            "needs_admin",
            "문제가 생긴 시각에 사용 시간 제한 또는 서버 종료 기록이 있어요. 담당자 확인이 필요해요.",
            "session_limit=yes",
            "끊긴 시각과 기술지원 자료를 고객사 VPN 담당자에게 전달해 주세요.",
            facts={"session_limit": "yes"},
        )
    return CheckResult(
        "session_admin_hint",
        "서버 세션 종료 안내 (참고)",
        "info",
        "사용 시간 제한이나 서버 종료 기록은 이번 점검에서 확인되지 않았어요.",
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
        "회사 설정에 따라 VPN 연결 후 외부 인터넷이 제한될 수 있어요.",
        "no config policy judgment",
        "인터넷 제한이 회사 설정인지 담당자에게 확인해 주세요.",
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
        f"선택하신 속도 저하 범위는 {label}예요. 응답 시간을 확인했어요."
    )
    if scope == SLOW_SCOPE_CONNECT:
        detail = (
            f"선택하신 속도 저하 범위는 {label}예요. "
            "이 점검은 연결 단계별 경과 시간을 측정하지 않으므로, 연결이 느린 원인이 확인되었다고 볼 수 없어요. "
            "문제가 계속되면 연결을 시작한 시각과 함께 기술지원 자료를 저장해 주세요."
        )
    elif scope == SLOW_SCOPE_INTERNAL:
        detail = (
            f"선택하신 속도 저하 범위는 {label}예요. 사내 시스템 응답 시간을 확인했어요."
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
            "VPN 프로그램이 지금 실행 중이지 않아요.",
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
            "VPN 서버 연결",
            "skip",
            "VPN 접속 주소가 없어 서버 연결은 확인하지 않았어요.",
            "",
            blocks_followup=True,
            facts={"skip_reason": "input_missing"},
        )
    result = test_destination(host, 443, do_https=False, log=_log)
    if result.tcp_ok:
        return CheckResult(
            "tcp_vpn",
            "VPN 서버 연결",
            "ok",
            f"VPN 서버({host})에 연결되었어요.",
            result.tcp_detail,
            evidence=[result.tcp_detail],
        )
    return CheckResult(
        "tcp_vpn",
        "VPN 서버 연결",
        "suspect",
        f"VPN 서버({host})에 연결하지 못했어요. 인터넷 연결, 방화벽 또는 접속 주소 문제일 수 있어요.",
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
            "VPN 서버 인증서 확인",
            "skip",
            "VPN 접속 주소가 없어 서버 인증서는 확인하지 않았어요.",
            "",
            facts={"skip_reason": "input_missing"},
        )
    result = test_destination(host, 443, do_https=True, log=_log, include_http=False)
    if result.tls_ok is True:
        return CheckResult(
            "tls_vpn",
            "VPN 서버 인증서 확인",
            "ok",
            "VPN 서버의 인증서를 정상적으로 확인했어요.",
            result.tls_detail,
            evidence=[result.tls_detail],
        )
    if result.tls_ok is False and "실행 안 함" in (result.tls_detail or ""):
        return CheckResult(
            "tls_vpn",
            "VPN 서버 인증서 확인",
            "skip",
            "서버에 연결되지 않아 인증서 검사는 진행하지 않았어요.",
            result.tls_detail,
            facts={"skip_reason": "predecessor", "because": "tcp"},
        )
    if result.tls_ok is False:
        cause = _tls_cause(result.tls_detail)
        return CheckResult(
            "tls_vpn",
            "VPN 서버 인증서 확인",
            "suspect",
            _server_tls_detail(cause),
            f"tls_cause={cause}",
            "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            evidence=[f"tls_cause={cause}"],
            facts={"cert_scope": "server_tls", "tls_cause": cause},
        )
    return CheckResult(
        "tls_vpn",
        "VPN 서버 인증서 확인",
        "skip",
        "서버에 연결되지 않아 인증서 검사는 진행하지 않았어요.",
        result.tls_detail or result.tcp_detail,
        facts={"skip_reason": "predecessor", "because": "tcp"},
    )


def check_https_public(_log: LogFn | None = None) -> CheckResult:
    from app.dest_test import test_destination

    result = test_destination("www.microsoft.com", 443, do_https=True, log=_log)
    mode, _path, _tech, _failed, _leftover, tunnel = _route_snapshot()
    if result.https_ok:
        detail = "외부 인터넷 사이트에 접속할 수 있었어요."
        if mode == "full" and tunnel == "connected":
            detail = "VPN이 연결된 상태에서 외부 인터넷 사이트에 접속할 수 있었어요."
        return CheckResult(
            "https_public",
            "인터넷 사이트 접속",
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
                "VPN은 연결되어 있지만 외부 인터넷 사이트에 접속하지 못했어요. "
                "회사에서 인터넷 접속을 제한했을 수 있어요."
            )
        else:
            block = "policy_possible"
            detail = (
                "VPN은 연결되어 있지만 외부 인터넷 사이트에 접속하지 못했어요. "
                "회사에서 인터넷 접속을 제한했을 수 있어요."
            )
    else:
        block = "unconfirmed"
        detail = (
            "외부 인터넷 사이트에 접속하지 못했어요."
        )
    return CheckResult(
        "https_public",
        "인터넷 사이트 접속",
        "suspect",
        detail,
        result.https_detail or result.tls_detail or result.tcp_detail,
            "문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요. 네트워크 설정은 직접 바꾸지 마세요.",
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
            "잠시 후 다시 점검해 주세요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        )
    avg = sum(times) / len(times)
    tech = f"samples_ms={[round(t, 1) for t in times]} avg={avg:.1f} measure=tcp_connect"
    facts = {"measure": "response_time", "stage": "tcp", "samples": str(len(times))}
    if avg > 500:
        return CheckResult(
            "latency_user_target",
            "업무 시스템 응답 시간",
            "info",
            f"업무 시스템에 연결하는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정) 평소보다 느리게 느껴지면 기술지원 자료를 저장해 주세요.",
            tech,
            "문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_user_target",
        "업무 시스템 응답 시간",
        "ok",
        f"업무 시스템에 연결하는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정)",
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
            "사내 시스템 주소 조회",
            "suspect",
            f"입력한 업무 시스템 주소({host})를 찾지 못했어요. 주소가 맞는지 확인해 주세요.",
            result.dns_detail,
            "주소 확인 후 다시 점검하거나, 계속되면 담당자에게 문의해 주세요.",
            evidence=[result.dns_detail or "", via_note],
        )
    if not tcp_ok:
        return CheckResult(
            "acl_admin_hint",
            "사내 시스템 연결",
            "suspect",
            f"업무 시스템에 연결하지 못했어요. ({host}:{port}) 접속 권한, 방화벽 또는 서버 상태 문제일 수 있어요.",
            result.tcp_detail,
            "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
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
            "「서버에 연결할 수 없습니다」라는 오류가 입력되었어요. 서버 접속 점검 결과를 함께 확인해 주세요.",
            redact_sensitive_text(text)[:200],
            "서버 접속 점검 결과를 함께 확인해 주세요.",
        )
    if "연결 장치" in text or "network access" in low:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "suspect",
            "「네트워크 접속 연결 장치를 찾을 수 없습니다」 유형으로 보입니다.",
            redact_sensitive_text(text)[:200],
            "상세 점검 결과에서 VPN 연결 장치의 상태를 확인해 주세요. 문제가 계속되면 기술지원 자료를 저장해 주세요.",
        )
    if "해지" in text or "revocation" in low or "crl" in low:
        return CheckResult(
            "error_message_hint",
            "오류 메시지 분류",
            "needs_admin",
            "인증서 해지 확인 오류로 보입니다. 해지 확인을 끄는 방법은 권장하지 않습니다.",
            redact_sensitive_text(text)[:200],
            "기술지원 자료를 저장해 담당자에게 전달해 주세요.",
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
        "입력하신 오류 문구를 기록했어요. 이 문구만으로는 문제의 원인을 알 수 없어요.",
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
            "문제가 생긴 시각 근처에 VPN 연결 초기화 또는 연결 실패 기록이 있어요.",
            "log_related=yes",
            "기술지원 자료를 모아 담당자에게 전달해 주세요.",
            fix_action="collect_logs",
            facts={"log_related": "yes"},
        )
    if relation == "unknown":
        detail = "VPN 프로그램 기록은 있지만, 문제가 생긴 시각을 알 수 없어 이번 멈춤과 관련 있는지는 확인하지 못했어요."
    elif relation == "unrelated":
        detail = "문제가 생긴 시각과 맞는 VPN 연결 실패 기록은 확인되지 않았어요."
    else:
        detail = (
            "「초기화 중」에서 멈춘 상태예요. "
            "문제가 생긴 시각과 맞는 VPN 프로그램 기록은 확인되지 않았어요."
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


def _id_token(value: str) -> str:
    """Last identifier component, so MS_NDISWANIP does not match MS_NDISWANIPV6."""
    text = (value or "").strip().lower().replace("/", "\\")
    if "\\" in text:
        text = text.rsplit("\\", 1)[-1]
    return text.strip()


def _instance_type_token(instance_id: str) -> str:
    token = _id_token(instance_id)
    # Instance IDs can end with an enumeration suffix such as &0.
    if "&" in token:
        token = token.split("&", 1)[0]
    return token


def _miniport_identity_conflict(dev: dict[str, object]) -> bool:
    """True when the identifiers of one device point to different Miniport types."""
    hw_ids = [str(h) for h in (dev.get("hardware_ids") or [])]  # type: ignore[union-attr]
    inst = _instance_type_token(str(dev.get("instance_id") or ""))
    hw_tokens = {_id_token(h) for h in hw_ids}
    by_id = {name for name, hwid, _tok in _EXPECTED_MINIPORTS if hwid.lower() in hw_tokens}
    by_id |= {name for name, _hwid, tok in _EXPECTED_MINIPORTS if inst == tok.lower()}
    if not by_id:
        return False
    desc = re.sub(r"\s*#\d+$", "", str(dev.get("description") or "").strip()).lower()
    by_name = {name for name, _hwid, _tok in _EXPECTED_MINIPORTS if desc == name.lower()}
    return len(by_id | by_name) > 1


def _miniport_identified_by_id(dev: dict[str, object], type_name: str) -> bool:
    """The hardware ID or instance ID names this type. A display name is not enough."""
    hw_tokens = {_id_token(str(h)) for h in (dev.get("hardware_ids") or [])}  # type: ignore[union-attr]
    inst = _instance_type_token(str(dev.get("instance_id") or ""))
    return any(
        name == type_name and (hwid.lower() in hw_tokens or inst == tok.lower())
        for name, hwid, tok in _EXPECTED_MINIPORTS
    )


def _match_miniport_type(dev: dict[str, object]) -> str | None:
    """Match a parsed PnP device to one of the 8 canonical WAN Miniport names.

    Hardware IDs and instance IDs are compared as exact tokens. Display names
    alone are not used, because a description match is not enough to select a
    device for removal.
    """
    if _miniport_identity_conflict(dev):
        return None
    hw_ids = [str(h).lower() for h in (dev.get("hardware_ids") or [])]  # type: ignore[union-attr]
    inst = _instance_type_token(str(dev.get("instance_id") or ""))

    for name, hwid, _inst_tok in _EXPECTED_MINIPORTS:
        if any(_id_token(h) == hwid.lower() for h in hw_ids):
            return name
    for name, _hwid, inst_tok in _EXPECTED_MINIPORTS:
        if inst and inst == inst_tok.lower():
            return name
    desc = str(dev.get("description") or "").strip().lower()
    for name, _hwid, _inst_tok in _EXPECTED_MINIPORTS:
        if desc and desc == name.lower():
            return name
    return None


def _is_disabled_status(status: str) -> bool:
    low = (status or "").lower()
    return any(tok in low for tok in ("disabled", "사용 안 함", "비활성"))


def _is_unknown_status(status: str) -> bool:
    low = (status or "").strip().lower()
    return not low or any(tok in low for tok in ("unknown", "알 수 없", "확인 불가"))


def _is_disconnected_status(status: str) -> bool:
    low = (status or "").lower()
    return any(tok in low for tok in ("disconnected", "연결 끊김", "연결되지 않음", "not present"))


def _is_started_status(status: str) -> bool:
    low = (status or "").strip().lower()
    return low.startswith("started") or "시작됨" in low


def _is_error_status(status: str) -> bool:
    low = (status or "").lower()
    if "없음" in low:
        return False
    return any(tok in low for tok in ("error", "오류", "problem", "문제"))


# Windows CM_PROB_* values that say the device is turned off or absent.
# Removing the device does not address them, so they never select a device.
PROTECTED_PROBLEM_CODES: dict[int, str] = {
    22: "사용 안 함",
    29: "펌웨어에서 사용 안 함",
    45: "연결되지 않음",
}


def parse_problem_code(value: object) -> int | None:
    """Normalize a PnP problem code to an integer.

    0 means that no problem was reported. None means the text could not be read
    as one value, and callers must not treat the device as faulty or healthy.
    Accepts forms such as 22, 0x16, 0x00000000, 00000016 (22), and
    22 (0x16) [CM_PROB_DISABLED].
    """
    text = str(value if value is not None else "").strip()
    if not text or text.lower() in ("none", "없음", "-"):
        return 0
    named_disabled = "CM_PROB_DISABLED" in text.upper()
    text = re.sub(r"CM_PROB_\w+", " ", text, flags=re.IGNORECASE)
    readings: list[set[int]] = []
    for token in re.findall(r"(?<![\w.])(0[xX][0-9a-fA-F]+|[0-9a-fA-F]+)(?![\w.])", text):
        if token[:2].lower() == "0x":
            readings.append({int(token, 16)})
        elif not any(ch.isdigit() for ch in token):
            continue
        elif not token.isdecimal():
            readings.append({int(token, 16)})
        elif len(token) > 1 and token.startswith("0"):
            # Zero-padded values can be hexadecimal. A second token must agree.
            readings.append({int(token, 10), int(token, 16)})
        else:
            readings.append({int(token, 10)})
    if named_disabled:
        readings.append({22})
    if not readings:
        return None
    common = set.intersection(*readings)
    if len(common) != 1:
        return None
    code = common.pop()
    return code if 0 <= code <= 0xFF else None


@dataclass(frozen=True)
class MiniportVerdict:
    """One device's state, used by both diagnosis and recovery.

    kind: other | hidden | healthy | fault | protected
    Only "fault" may be selected for removal.
    """

    kind: str
    type_name: str = ""
    status: str = ""
    problem_code: int | None = 0
    reason: str = ""

    @property
    def removable(self) -> bool:
        return self.kind == "fault"


def classify_miniport_device(dev: dict[str, object]) -> MiniportVerdict:
    """Classify one PnP device. Protective states are decided before any fault."""
    status = str(dev.get("status") or "").strip()
    code = parse_problem_code(dev.get("problem_code"))
    if _miniport_identity_conflict(dev):
        return MiniportVerdict("protected", "", status, code, "식별 정보 불일치")
    type_name = _match_miniport_type(dev)
    if not type_name:
        return MiniportVerdict("other", "", status, code)

    def _verdict(kind: str, reason: str = "") -> MiniportVerdict:
        return MiniportVerdict(kind, type_name or "", status, code, reason)

    if _is_disconnected_status(status):
        return _verdict("hidden")
    if _is_disabled_status(status):
        return _verdict("protected", "사용 안 함")
    if _is_unknown_status(status):
        return _verdict("protected", "상태 확인 불가")
    if code is None:
        return _verdict("protected", "문제 코드 확인 불가")
    if code in PROTECTED_PROBLEM_CODES:
        return _verdict("protected", PROTECTED_PROBLEM_CODES[code])
    started = _is_started_status(status)
    if started and code == 0:
        return _verdict("healthy")
    if started:
        return _verdict("protected", "시작됨 상태와 문제 코드가 서로 다름")
    if code == 0 and not _is_error_status(status):
        return _verdict("protected", "오류로 확정할 수 없는 상태")
    if not _miniport_identified_by_id(dev, type_name):
        return _verdict("protected", "표시 이름만 일치")
    return _verdict("fault", f"문제 코드 {code}" if code else f"상태 {status}")


def _evaluate_wan_miniports(devices: list[dict[str, object]]) -> CheckResult:
    grouped_active: dict[str, list[tuple[dict[str, object], MiniportVerdict]]] = {
        n: [] for n, _, _ in _EXPECTED_MINIPORTS
    }
    grouped_hidden: dict[str, int] = {n: 0 for n, _, _ in _EXPECTED_MINIPORTS}

    conflicts = 0
    for dev in devices:
        verdict = classify_miniport_device(dev)
        if verdict.kind == "other":
            continue
        if not verdict.type_name:
            conflicts += 1
        elif verdict.kind == "hidden":
            grouped_hidden[verdict.type_name] += 1
        else:
            grouped_active[verdict.type_name].append((dev, verdict))

    missing: list[str] = []
    errored: list[str] = []
    duplicates: list[str] = []
    hidden_notes: list[str] = []
    unconfirmed: list[str] = []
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

        faults = [(d, v) for d, v in active if v.kind == "fault"]
        protected = [(d, v) for d, v in active if v.kind == "protected"]

        dup_note = f" · 중복 등록 {len(active)}개" if len(active) > 1 else ""
        hid_note = f" · 숨김 잔존 {hidden_n}개" if hidden_n else ""
        if faults:
            dev, verdict = faults[0]
            raw_code = str(dev.get("problem_code") or "").strip()
            err_str = f"오류 코드: {raw_code}" if verdict.problem_code else f"비정상 상태: {verdict.status}"
            errored.append(f"{name} ({err_str})")
            evidence.append(f"{name}: 존재 | 상태: {verdict.status} | {err_str}{dup_note}{hid_note}")
        elif not protected:
            st = active[0][1].status or "Started"
            evidence.append(f"{name}: 존재 | 상태: {st} | 오류 코드: 없음{dup_note}{hid_note}")
        for dev, verdict in protected:
            raw_code = str(dev.get("problem_code") or "").strip() or "없음"
            evidence.append(
                f"{name}: 존재 | 상태: {verdict.status or 'Unknown'} | 문제 코드: {raw_code} | "
                f"{verdict.reason} — 제거 대상 아님{dup_note}{hid_note}"
            )
            unconfirmed.append(f"{name} ({verdict.reason})")

    present_types = len(_EXPECTED_MINIPORTS) - len(missing)
    tech = (
        f"present_types={present_types}/{len(_EXPECTED_MINIPORTS)}, "
        f"missing={len(missing)}, errored={len(errored)}, "
        f"duplicates={len(duplicates)}, hidden={len(hidden_notes)}, protected={len(unconfirmed)}"
    )

    if conflicts:
        return CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            "unknown",
            "VPN 연결 장치의 식별 정보가 서로 달라 장치 상태를 확정하지 못했어요. 장치는 변경하지 않아요.",
            tech + f", identity_conflicts={conflicts}",
            evidence=evidence,
            facts={"miniport_fault": "unknown"},
        )

    if unconfirmed and not missing and not errored:
        return CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            "unknown",
            "VPN 연결 장치 중 상태를 확인하지 못했거나 사용 안 함으로 표시된 장치가 있어요. "
            "이 상태만으로 장치를 제거하지 않아요.",
            tech,
            evidence=evidence,
            facts={"miniport_fault": "unknown"},
        )

    if missing or errored:
        parts: list[str] = []
        if missing:
            parts.append(f"빠진 장치 {len(missing)}개: {', '.join(m.removeprefix('WAN Miniport ') for m in missing)}")
        if errored:
            parts.append(f"오류가 확인된 장치 {len(errored)}개")
        return CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            "pc_issue",
            f"VPN 연결에 필요한 Windows 장치에 문제가 있어요. ({' / '.join(parts)})",
            tech,
            "아래의 장치 복구를 진행한 뒤 다시 점검해 주세요.",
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
            "VPN 연결 장치",
            "suspect",
            "VPN 연결에 필요한 Windows 장치는 모두 시작된 상태예요. 빠지거나 오류가 난 장치는 없어요. "
            "정상 상태의 중복 장치는 일반 복구에서 제거하지 않아요. "
            + " ".join(notes),
            tech,
            evidence=evidence,
            facts={"miniport_fault": "duplicate"},
        )

    return CheckResult(
        "wan_miniport_hint",
        "VPN 연결 장치",
        "ok",
            f"VPN 연결에 필요한 Windows 장치 {present_types}개가 모두 정상 상태예요.",
        tech,
        evidence=evidence,
        facts={"miniport_fault": "ok"},
    )


def check_wan_miniport_hint(_log: LogFn | None = None) -> CheckResult:
    code, out = _run(["pnputil", "/enum-devices", "/class", "Net", "/ids"], timeout=20)
    if code != 0 or not out.strip():
        return CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            "unknown",
            "VPN 연결에 필요한 Windows 장치 목록을 확인하지 못했어요.",
            f"rc={code}, out={out.strip()[:160]}",
            "프로그램을 관리자 권한으로 실행한 뒤 다시 점검해 주세요.",
            evidence=[f"pnputil 종료 코드: {code}"],
        )
    devices = _parse_pnputil_net_devices(out)
    if not devices:
        return CheckResult(
            "wan_miniport_hint",
            "VPN 연결 장치",
            "unknown",
            "네트워크 장치 목록을 읽지 못해 VPN 연결에 필요한 Windows 장치 상태를 확인하지 못했어요.",
            out.strip()[:160],
            evidence=["pnputil 출력에서 네트워크 장치를 식별하지 못함"],
        )
    return _evaluate_wan_miniports(devices)


def check_bigip_possible_hint(_log: LogFn | None = None) -> CheckResult:
    return CheckResult(
        "bigip_possible_hint",
        "서버 측 확인 안내 (참고)",
        "info",
        "PC에서 확인되지 않은 문제는 VPN 서버 쪽 확인이 필요할 수 있어요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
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
            "사이트 주소 조회 시간",
            "unknown",
            "사이트 주소를 찾지 못해 응답 시간을 측정하지 못했어요.",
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
            "사이트 주소 조회 시간",
            "info",
            f"사이트 주소를 찾는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정)",
            tech,
            "느리게 느껴지는 상태가 계속되면 기술지원 자료를 저장해 주세요.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_dns",
        "사이트 주소 조회 시간",
        "ok",
        f"사이트 주소를 찾는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정)",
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
            "인터넷 사이트 응답 시간",
            "unknown",
            "인터넷 사이트의 응답 시간을 측정하지 못했어요.",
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
            "인터넷 사이트 응답 시간",
            "info",
            f"인터넷 사이트가 응답하는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정)",
            tech,
            "느리게 느껴지는 상태가 계속되면 기술지원 자료를 저장해 주세요.",
            evidence=[tech],
            facts=facts,
        )
    return CheckResult(
        "latency_https",
        "인터넷 사이트 응답 시간",
        "ok",
        f"인터넷 사이트가 응답하는 데 평균 {avg:.0f}ms가 걸렸어요. ({len(times)}회 측정)",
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
    "install_storage": "설치 저장 공간",
    "msi_product_events": "설치 실패 기록",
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
    "https_public": "인터넷 사이트 접속",
    "routing_default": "기본 네트워크 경로",
    "latency_dns": "사이트 주소 조회 시간",
    "latency_https": "인터넷 사이트 응답 시간",
    "tunnel_policy_hint": "회사 인터넷 정책",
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
# Post-disconnect diagnosis assumes the VPN is no longer connected.
_POST_DISCONNECT_SYMPTOM = "post_disconnect_net"
_POST_DISCONNECT_CHECK_IDS = frozenset(
    {
        "routing_default",
        "dns_public",
        "https_public",
        "proxy_settings",
        "internet_basic",
        "post_disconnect_net_hint",
    }
)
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


def _post_disconnect_precondition(result: CheckResult) -> CheckResult:
    """Decide whether post-disconnect checks may run from detected and selected state."""
    tunnel = str(result.facts.get("tunnel") or "unknown")
    answer = str(result.facts.get("user_answer") or "")
    mismatch = str(result.facts.get("mismatch") or "") == "yes"
    if not answer:
        from app.diag_context import get_diag_context

        answer = get_diag_context().vpn_link_answer
    gate = ""
    detail = result.user_detail
    if mismatch or (answer == "connected" and tunnel == "disconnected") or (
        answer == "disconnected" and tunnel == "connected"
    ):
        gate = "mismatch"
        detail = (
            "프로그램이 감지한 연결과 선택하신 상태가 다릅니다. "
            "VPN 프로그램에서 연결 상태를 다시 확인한 뒤 점검을 진행해 주세요."
        )
    elif tunnel == "connected" or answer == "connected":
        gate = "post_connected"
        detail = (
            "VPN이 연결된 상태에서는 VPN 종료 후 인터넷 문제를 판단하지 않아요. "
            "VPN 프로그램에서 연결을 종료한 뒤 다시 점검해 주세요. "
            "이 프로그램은 VPN 연결을 종료하지 않아요."
        )
    elif tunnel != "disconnected":
        gate = "post_unknown"
        detail = (
            "VPN 연결이 종료되었는지 확인하지 못했어요. "
            "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요."
        )
    facts = dict(result.facts)
    facts["tunnel"] = tunnel
    facts["user_answer"] = answer
    facts["post_gate"] = gate
    if gate == "mismatch":
        facts["mismatch"] = "yes"
    status = result.status
    if gate:
        status = "unknown"
    elif tunnel == "disconnected":
        status = "info"
        detail = "VPN이 연결되지 않은 상태로 확인되어 VPN 종료 후 네트워크를 점검해요."
    return CheckResult(
        result.id,
        result.user_label,
        status,
        detail,
        result.tech_detail,
        "VPN 프로그램에서 연결 상태를 확인해 주세요." if gate else "",
        evidence=list(result.evidence),
        facts=facts,
    )


def _reevaluate_connection_change(report: DiagnosisReport) -> None:
    """If the tunnel changed while checks ran, do not keep conclusions from the earlier state."""
    if report.cancelled:
        return
    symptom_id = report.symptom_id
    if symptom_id != _POST_DISCONNECT_SYMPTOM and symptom_id not in _VPN_PREMISED_SYMPTOMS:
        return
    if symptom_id == "slow":
        from app.diag_context import SLOW_SCOPE_CONNECT, get_diag_context

        if get_diag_context().slow_scope == SLOW_SCOPE_CONNECT:
            return
    initial = next((item for item in report.results if item.id == "vpn_tunnel_state"), None)
    if initial is None:
        return
    if symptom_id == _POST_DISCONNECT_SYMPTOM and str(initial.facts.get("post_gate") or ""):
        return
    if str(initial.facts.get("mismatch") or "") == "yes":
        return
    if symptom_id in _VPN_PREMISED_SYMPTOMS and str(initial.facts.get("tunnel") or "") == "disconnected":
        # Destination checks were already withheld because the VPN was disconnected.
        return
    initial_state = str(initial.facts.get("tunnel") or "unknown")
    if initial_state not in ("connected", "disconnected"):
        return
    try:
        from app.vpn_monitor import probe_vpn_tunnel_state

        final_state, evidence = probe_vpn_tunnel_state()
    except Exception:  # noqa: BLE001
        final_state, evidence = "unknown", []
    if final_state == initial_state:
        return

    initial.facts = dict(initial.facts)
    initial.facts["initial_tunnel"] = initial_state
    initial.facts["final_tunnel"] = final_state
    initial.facts["state_changed"] = "yes"
    initial.evidence = [*initial.evidence, *evidence, f"initial={initial_state}", f"final={final_state}"]
    initial.status = "unknown"
    if symptom_id == _POST_DISCONNECT_SYMPTOM:
        initial.facts["post_gate"] = "post_changed"
        initial.user_detail = (
            "점검 도중 VPN 연결 상태가 바뀌었어요. "
            "이번 결과를 VPN 종료 후 인터넷 문제로 판단하지 않아요. "
            "VPN 연결을 종료한 상태에서 다시 점검해 주세요."
        )
        targets = _POST_DISCONNECT_CHECK_IDS
        gate = "post_changed"
        message = (
            "점검 도중 VPN 연결 상태가 바뀌어 이 결과를 VPN 종료 후 상태로 판단하지 않았어요. "
            "VPN 연결을 종료한 상태에서 다시 점검해 주세요."
        )
    else:
        initial.facts["vpn_gate"] = "changed"
        initial.user_detail = (
            "점검 도중 VPN 연결 상태가 바뀌었어요. "
            "VPN 연결이 필요한 항목의 결과를 현재 상태로 판단하지 않아요. "
            "연결 상태를 확인한 뒤 다시 점검해 주세요."
        )
        targets = _VPN_DEST_CHECK_IDS | {"routing_default"}
        gate = "changed"
        message = (
            "점검 도중 VPN 연결 상태가 바뀌어 이 항목의 결과를 현재 연결 상태로 판단하지 않았어요. "
            "연결 상태를 확인한 뒤 다시 점검해 주세요."
        )
    initial.fix_hint = ""
    for item in report.results:
        if item.id not in targets:
            continue
        item.status = "skip"
        item.user_detail = message
        item.fix_hint = ""
        item.fix_action = ""
        item.facts = {
            "skip_reason": "environment",
            "vpn_gate": gate,
            "because": gate,
            "state_changed": "yes",
        }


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
    if symptom_id in _VPN_PREMISED_SYMPTOMS and "vpn_tunnel_state" in unique_ids:
        unique_ids = ["vpn_tunnel_state", *[cid for cid in unique_ids if cid != "vpn_tunnel_state"]]
    if symptom_id == _POST_DISCONNECT_SYMPTOM:
        # Confirm the disconnected precondition before any post-disconnect check.
        unique_ids = ["vpn_tunnel_state", *[cid for cid in unique_ids if cid != "vpn_tunnel_state"]]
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
                elif reason == "vpn_unknown":
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        "VPN 연결 여부를 확인하지 못해 이 항목은 실행하지 않았습니다. "
                        "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요.",
                        f"skipped vpn_unknown ({cid})",
                        facts={
                            "skip_reason": "environment",
                            "vpn_gate": "unknown",
                            "because": "vpn_unknown",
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
                elif reason in ("post_connected", "post_unknown", "post_changed"):
                    messages = {
                        "post_connected": (
                            "VPN이 연결된 상태여서 VPN 종료 후 인터넷 문제는 점검하지 않았어요. "
                            "VPN 프로그램에서 연결을 종료한 뒤 다시 점검해 주세요."
                        ),
                        "post_unknown": (
                            "VPN 연결이 종료되었는지 확인하지 못해 이 항목은 점검하지 않았어요. "
                            "VPN 프로그램에서 연결 상태를 확인한 뒤 다시 점검해 주세요."
                        ),
                        "post_changed": (
                            "점검 도중 VPN 연결 상태가 바뀌어 이 결과를 VPN 종료 후 상태로 판단하지 않았어요. "
                            "VPN 연결을 종료한 상태에서 다시 점검해 주세요."
                        ),
                    }
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        messages[reason],
                        f"skipped {reason} ({cid})",
                        facts={
                            "skip_reason": "environment",
                            "vpn_gate": reason,
                            "because": reason,
                        },
                    )
                else:
                    result = CheckResult(
                        cid,
                        start_label,
                        "skip",
                        "앞 항목을 확인한 뒤에 진행할 수 있어 이번에는 검사하지 않았어요.",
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
                    "이 항목을 확인하지 못했어요. 잠시 후 다시 점검해 주세요.",
                    str(exc),
                )
            completed += 1
            if progress_cb:
                try:
                    progress_cb(completed, total, result.user_label)
                except Exception:  # noqa: BLE001
                    pass
            if cid == "vpn_tunnel_state" and symptom_id == _POST_DISCONNECT_SYMPTOM:
                result = _post_disconnect_precondition(result)
            if (
                cid == "vpn_tunnel_state"
                and symptom_id in {
                    "install_update_fail",
                    "not_running",
                    "login_page_fail",
                    "auth_fail",
                    "stuck_initializing",
                    "browser_vpn",
                }
                and str(result.facts.get("tunnel") or "") == "disconnected"
                and str(result.facts.get("mismatch") or "") != "yes"
            ):
                result.user_detail = (
                    "현재 VPN은 연결되지 않은 상태예요. "
                    "연결 과정에서 문제가 발생한 경우에는 이 상태만으로 원인을 확인할 수 없어요. "
                    "점검한 범위에서 원인이 확인되지 않았다면 기술지원 자료를 저장해 주세요."
                )
            report.results.append(result)
            if cid == "vpn_tunnel_state" and symptom_id == _POST_DISCONNECT_SYMPTOM:
                gate = str(result.facts.get("post_gate") or "")
                if gate:
                    reason = "vpn_mismatch" if gate == "mismatch" else gate
                    for dep in _POST_DISCONNECT_CHECK_IDS:
                        skip_reasons.setdefault(dep, reason)
            if cid == "vpn_tunnel_state" and symptom_id in _VPN_PREMISED_SYMPTOMS:
                tunnel = str(result.facts.get("tunnel") or "unknown")
                mismatch = str(result.facts.get("mismatch") or "") == "yes"
                connection_delay = False
                if symptom_id == "slow":
                    from app.diag_context import SLOW_SCOPE_CONNECT, get_diag_context

                    connection_delay = get_diag_context().slow_scope == SLOW_SCOPE_CONNECT
                if connection_delay:
                    pass
                elif mismatch:
                    for dep in _VPN_DEST_CHECK_IDS | {"routing_default"}:
                        skip_reasons.setdefault(dep, "vpn_mismatch")
                elif tunnel == "disconnected":
                    for dep in _VPN_DEST_CHECK_IDS | {"routing_default"}:
                        skip_reasons.setdefault(dep, "vpn_disconnected")
                elif tunnel != "connected":
                    # Actual connection was not confirmed. A user answer of
                    # "connected" does not establish the connection premise.
                    for dep in _VPN_DEST_CHECK_IDS | {"routing_default"}:
                        skip_reasons.setdefault(dep, "vpn_unknown")
                    result.facts = dict(result.facts)
                    result.facts["vpn_gate"] = "unknown"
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

    _reevaluate_connection_change(report)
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
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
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
