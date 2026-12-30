"""End-user diagnosis result — simple next actions + collapsed technical detail."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.diagnose import CheckResult, DiagnosisReport
from app.user_symptoms import RecoveryActionSpec, get_symptom
from app.widgets import (
    make_card,
    page_header,
    primary_button,
    secondary_button,
)

_STATUS_UI = {
    "ok": ("정상", "healthOk"),
    "suspect": ("추가 확인", "healthWarn"),
    "pc_issue": ("오류", "healthBad"),
    "unknown": ("확인 불가", "healthPending"),
    "needs_admin": ("담당자 확인", "healthPending"),
    "info": ("참고", "healthPending"),
    "skip": ("미검사", "healthPending"),
}

_RUN_STATE_UI = {
    "idle": ("대기 중", "healthPending"),
    "running": ("작업 진행 중…", "healthPending"),
    "command_done": ("복구 작업 완료", "healthOk"),
    "resolved": ("복구 후 점검 완료", "healthOk"),
    "success": ("복구 작업 완료", "healthOk"),
    "partial": ("일부만 완료", "healthWarn"),
    "partial_reboot": ("일부 실패 · 재부팅 필요", "healthBad"),
    "mandatory_failed": ("마무리 작업 실패", "healthBad"),
    "failed": ("복구 실패", "healthBad"),
    "cancelled": ("중지됨", "healthWarn"),
    "reboot_needed": ("재부팅 필요", "healthWarn"),
    "reboot_required": ("설치 후 재부팅 필요", "healthWarn"),
    "recheck_failed": ("다시 확인 필요", "healthWarn"),
    "needs_check": ("복구 후 추가 확인 필요", "healthWarn"),
}

_FULL_WIDTH_BUTTON_HEIGHT = 42

# Shown when only a folder is left. The guide PDF gives the same advice.
FOLDER_NOTICE = "민감한 정보가 남아 있을 수 있으니 폴더 전체를 보내지 말고 담당자에게 필요한 파일을 문의해 주세요."
PARTIAL_PACK_NOTICE = "ZIP 파일을 담당자에게 전달하면서 일부 자료가 빠졌을 수 있다고 알려 주세요."

_PROGRESS_TEXT = {
    "precheck": (
        "사전 확인 중",
        "작업을 시작하기 전에 필요한 내용을 확인하고 있어요. 확인이 끝날 때까지 기다려 주세요.",
    ),
    "running": (
        "복구 진행 중",
        "작업이 진행 중이에요. 작업이 끝날 때까지 프로그램을 종료하지 마세요.",
    ),
    "collecting": (
        "기술지원 자료 수집 중",
        "담당자에게 전달할 자료를 모으고 있어요. 수집이 끝날 때까지 기다려 주세요.",
    ),
    "recheck": (
        "복구 후 다시 점검 중",
        "복구 작업 후 선택한 문제를 다시 점검하고 있어요. 점검이 끝나면 결과를 확인할 수 있어요.",
    ),
    "stopping": (
        "중지 요청됨",
        "중지를 요청했어요. 안전하게 멈출 수 있는 시점에 작업을 멈춰요.",
    ),
    "done": (
        "복구 완료",
        "복구 작업이 끝났어요. 문제가 해결되었는지는 다시 점검한 결과와 VPN 사용으로 확인해 주세요.",
    ),
    "failed": (
        "복구 실패",
        "복구 작업을 끝내지 못했어요. 상세 실행 로그에서 내용을 확인할 수 있어요.",
    ),
    "partial": (
        "일부 완료",
        "일부 항목만 완료되었어요. 상세 실행 로그에서 완료되지 않은 항목을 확인할 수 있어요.",
    ),
    "reboot": (
        "재부팅 필요",
        "변경한 내용을 적용하려면 PC를 다시 시작해야 해요. PC를 다시 시작한 뒤 상태를 확인해 주세요.",
    ),
    "cancelled": (
        "작업 중지",
        "작업이 중지되었어요. 상세 실행 로그에서 현재 상태를 확인할 수 있어요.",
    ),
    "collect_done": (
        "기술지원 자료 수집 완료",
        "기술지원 자료를 저장했어요. 저장한 파일을 담당자에게 전달해 주세요.",
    ),
    "collect_failed": (
        "기술지원 자료 수집 실패",
        "기술지원 자료를 저장하지 못했어요. 잠시 후 다시 저장해 주세요.",
    ),
    "collect_partial": (
        "기술지원 자료 일부 수집",
        f"일부 자료는 모으지 못했어요. {FOLDER_NOTICE}",
    ),
    "pack_partial": (
        "기술지원 자료 일부 저장",
        f"일부 자료는 모으지 못했을 수 있어요. {PARTIAL_PACK_NOTICE}",
    ),
    "pack_unconfirmed": (
        "기술지원 자료 저장 확인 필요",
        f"ZIP 파일을 완성하지 못했어요. {FOLDER_NOTICE}",
    ),
    "not_started": (
        "작업을 시작하지 않음",
        "사전 확인 과정에서 작업이 중단되어 PC 설정은 바뀌지 않았어요.",
    ),
    "unknown": (
        "작업 결과 확인 필요",
        "작업 결과를 확인할 수 없어요. 상세 실행 로그에서 실행 기록을 확인해 주세요.",
    ),
}


_RECOVERY_DONE = {
    "repair_wan_miniport": "VPN 연결에 필요한 Windows 장치 복구 작업이 끝났어요.",
    "reinstall_edge_client": "VPN 프로그램을 다시 설치하는 작업이 끝났어요.",
    "launch_installer": "VPN 프로그램 설치 작업이 끝났어요.",
    "restart_f5_processes": "VPN 프로그램을 다시 시작하는 작업이 끝났어요.",
    "restart_f5_services": "VPN 관련 서비스를 다시 시작하는 작업이 끝났어요.",
    "restart_vpn_services": "Windows의 VPN 기능을 다시 시작하는 작업이 끝났어요.",
    "install_root_certs": "설치 파일 확인용 인증서를 설치하는 작업이 끝났어요.",
    "flush_dns": "사이트 주소를 찾을 때 사용하는 임시 저장 정보를 정리했어요.",
    "netsh_reset": "Windows 네트워크 설정 초기화 작업이 끝났어요.",
    "run_sfc": "Windows 시스템 파일 검사가 끝났어요.",
    "run_dism_restore": "Windows 구성 복구 작업이 끝났어요.",
    "collect_logs": "기술지원 자료 수집이 끝났어요.",
}

_SYMPTOM_RETRY = {
    "install_update_fail": "VPN 설치나 업데이트를 다시 시도해 보고 문제가 해결되었는지 확인해 주세요.",
    "not_running": "VPN 프로그램을 다시 실행해 보고 문제가 해결되었는지 확인해 주세요.",
    "login_page_fail": "VPN에 다시 접속해 로그인 화면이 나타나는지 확인해 주세요.",
    "auth_fail": "다시 로그인해 보고 문제가 해결되었는지 확인해 주세요.",
    "stuck_initializing": "VPN에 다시 연결해 보고 ‘초기화 중’ 화면이 넘어가는지 확인해 주세요.",
    "browser_vpn": "VPN에 다시 연결해 보고 문제가 해결되었는지 확인해 주세요.",
    "no_internet_after": "VPN에 연결한 뒤 인터넷 사이트가 열리는지 확인해 주세요.",
    "no_internal": "VPN에 연결한 뒤 업무 시스템에 접속되는지 확인해 주세요.",
    "disconnect_reconnect": "VPN에 다시 연결해 사용하면서 연결이 유지되는지 확인해 주세요.",
    "slow": "VPN을 다시 사용해 보고 속도가 나아졌는지 확인해 주세요.",
    "post_disconnect_net": "VPN 연결을 종료한 상태에서 인터넷 사이트가 열리는지 확인해 주세요.",
    "other_error": "문제가 발생했던 작업을 다시 시도해 보고 오류가 계속되는지 확인해 주세요.",
    "full_scan": "VPN을 다시 사용해 보고 문제가 해결되었는지 확인해 주세요.",
}


def post_recovery_message(
    *,
    symptom_id: str,
    action_id: str = "",
    outcome: str = "",
    post_check_completed: bool = False,
    reboot_needed: bool = False,
    remaining: bool = False,
    device_ok: bool = False,
) -> tuple[str, str]:
    """One user-facing title and body for the post-recovery card."""
    retry = _SYMPTOM_RETRY.get(
        symptom_id, "VPN을 다시 사용해 보고 문제가 해결되었는지 확인해 주세요."
    )
    done = _RECOVERY_DONE.get(action_id, "복구 작업이 끝났어요.")
    support = "문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요."

    if action_id == "collect_logs":
        if outcome in ("failed", "mandatory_failed", "recheck_failed"):
            return (
                "기술지원 자료를 수집하지 못했어요",
                "자료 수집 중 문제가 발생해 자료를 모두 모으지 못했어요. "
                "잠시 후 기술지원 자료 저장을 다시 시도해 주세요. 계속 실패하면 담당자에게 알려 주세요.",
            )
        if outcome == "partial":
            return (
                "기술지원 자료를 일부만 수집했어요",
                f"일부 자료는 모으지 못했어요. {FOLDER_NOTICE}",
            )
        if outcome == "cancelled":
            return (
                "기술지원 자료 수집이 중지되었어요",
                "자료 수집이 중간에 중지되었어요. 필요하면 기술지원 자료 저장을 다시 진행해 주세요.",
            )
        if outcome in ("unknown", ""):
            return (
                "기술지원 자료 수집 결과를 확인하지 못했어요",
                "자료가 저장되었는지 확인할 수 없어요. 저장 위치를 확인하거나 기술지원 자료 저장을 다시 진행해 주세요.",
            )
        return (
            "기술지원 자료 수집이 끝났어요",
            "담당자에게 전달할 자료를 모았어요. 저장한 파일을 담당자에게 전달해 주세요. "
            f"{retry}",
        )
    if reboot_needed or outcome in ("reboot_needed", "partial_reboot"):
        if outcome == "partial_reboot":
            title = "복구 작업이 일부만 완료되었어요"
            body = (
                "일부 작업이 완료되지 않았고, 변경한 내용을 적용하려면 PC를 다시 시작해야 해요. "
                "PC를 다시 시작한 뒤 상태를 확인해 주세요. "
            )
        else:
            title = "PC를 다시 시작해 주세요"
            body = (
                f"{done} 변경한 내용을 적용하려면 PC를 다시 시작해야 해요. "
                f"PC를 다시 시작한 다음, {retry} "
            )
        return title, body + support
    if outcome in ("failed", "mandatory_failed"):
        return (
            "복구 작업을 끝내지 못했어요",
            "복구 작업 중 문제가 발생했어요. ‘상세 점검 결과 보기’에서 현재 상태를 확인해 주세요. "
            "문제가 계속되면 같은 작업을 반복하지 말고 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        )
    if outcome == "cancelled":
        return (
            "복구 작업이 중지되었어요",
            "작업이 중간에 중지되었어요. ‘상세 점검 결과 보기’에서 현재 상태를 확인해 주세요. "
            f"{support}",
        )
    if outcome == "partial":
        return (
            "복구 작업이 일부만 완료되었어요",
            "일부 항목은 완료되지 않았어요. ‘상세 점검 결과 보기’에서 현재 상태를 확인해 주세요. "
            f"{support}",
        )
    if outcome == "recheck_failed":
        return (
            "복구 작업 후에도 문제가 남아 있어요",
            f"{done} 다시 확인한 결과, 일부 항목은 아직 정상 상태로 확인되지 않았어요. "
            "같은 작업을 반복하지 말고 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        )
    if outcome == "unknown":
        return (
            "복구 작업 결과를 확인하지 못했어요",
            "작업이 완료되었는지 확인할 수 없어요. ‘상세 점검 결과 보기’에서 실행 기록을 확인해 주세요. "
            f"{support}",
        )
    if outcome and outcome != "ok":
        return (
            "복구 작업 결과를 확인하지 못했어요",
            "작업 결과를 확인할 수 없어요. ‘상세 점검 결과 보기’에서 실행 기록을 확인해 주세요. "
            f"{support}",
        )
    if post_check_completed and remaining:
        return (
            "복구 작업이 끝났어요",
            f"{done} 다시 점검한 결과, 아직 확인이 필요한 항목이 남아 있어요. "
            f"{retry} 문제가 계속되면 같은 작업을 반복하지 말고 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        )
    body = done
    if action_id == "repair_wan_miniport" and post_check_completed and device_ok:
        body = "VPN 연결에 필요한 Windows 장치가 정상 상태로 확인되었어요."
    elif post_check_completed and action_id != "collect_logs":
        body = f"{done} 다시 점검한 결과에서는 이전에 확인된 문제가 더 이상 보이지 않았어요."
    if not post_check_completed:
        body = f"{done} 다시 점검이 끝나기 전에는 현재 상태를 확인할 수 없어요."
    return "복구 작업이 끝났어요", f"{body} {retry}"


def compute_recommended_actions(
    report: DiagnosisReport,
    blocked_actions: set[str] | frozenset[str] | None = None,
) -> list[tuple[RecoveryActionSpec, str]]:
    """Advise recovery from symptom + observations. Status alone does not decide."""
    from app.judgment import CaseJudgment, judge

    case = getattr(report, "judgment", None)
    if blocked_actions or not isinstance(case, CaseJudgment):
        case = judge(report, blocked_actions=blocked_actions)
        report.judgment = case
    return list(case.advice_pairs)


def classify_result_kind(
    report: DiagnosisReport,
    *,
    after_recovery: bool = False,
) -> str:
    """A findings · C admin · D input · Q query failure · N clear · E after recovery."""
    from app.judgment import screen_kind

    return screen_kind(report, after_recovery=after_recovery)


class _ExpandableDiagRow(QFrame):
    def __init__(
        self,
        result: CheckResult,
        parent: QWidget | None = None,
        *,
        allowed_actions: set[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("healthChip")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._expanded = False
        lines: list[str] = []
        if result.user_detail:
            lines.append(result.user_detail)
        if result.evidence:
            lines.extend(result.evidence)
        elif result.tech_detail:
            lines.append(f"상세: {result.tech_detail}")
        from app.judgment import visible_check_hint

        hint = visible_check_hint(result, allowed_actions)
        if hint:
            lines.append(f"참고: {hint}")
        self._has_details = bool(lines)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)
        head = QHBoxLayout()
        self._arrow = QLabel("▸" if self._has_details else "")
        self._arrow.setObjectName("muted")
        self._arrow.setFixedWidth(12)
        head.addWidget(self._arrow)
        name = QLabel(result.user_label)
        name.setWordWrap(True)
        head.addWidget(name, stretch=1)
        label_txt, obj = _STATUS_UI.get(result.status, ("기타", "healthPending"))
        badge = QLabel(label_txt)
        badge.setObjectName(obj)
        badge.style().unpolish(badge)
        badge.style().polish(badge)
        head.addWidget(badge, alignment=Qt.AlignmentFlag.AlignRight)
        root.addLayout(head)
        self._detail_box = QWidget(self)
        dlay = QVBoxLayout(self._detail_box)
        dlay.setContentsMargins(18, 4, 4, 2)
        dlay.setSpacing(3)
        for line in lines:
            lbl = QLabel(f"· {line}")
            lbl.setObjectName("muted")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            dlay.addWidget(lbl)
        self._detail_box.hide()
        root.addWidget(self._detail_box)
        if self._has_details:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle(self) -> None:
        if not self._has_details:
            return
        self._expanded = not self._expanded
        self._detail_box.setVisible(self._expanded)
        self._arrow.setText("▾" if self._expanded else "▸")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle()
        super().mouseReleaseEvent(event)


class UserProgressPage(QWidget):
    cancel = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._item_labels: list[str] = []
        self._item_states: list[str] = []  # waiting | running | done | cancelled
        self._item_rows: list[QLabel] = []
        self._completed = 0
        self._total = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 8)
        root.setSpacing(10)

        card = make_card()
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(8)
        self.header = page_header("점검 진행 중", "선택한 증상을 확인하고 있어요.")
        card_lay.addWidget(self.header)
        self.symptom_lbl = QLabel("")
        self.symptom_lbl.setObjectName("cardTitle")
        self.symptom_lbl.setWordWrap(True)
        card_lay.addWidget(self.symptom_lbl)
        self.status = QLabel("점검을 준비하고 있어요…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        card_lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFormat("%v / %m")
        card_lay.addWidget(self.bar)
        card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root.addWidget(card)

        self.check_host = QWidget()
        self.check_lay = QVBoxLayout(self.check_host)
        self.check_lay.setContentsMargins(4, 0, 4, 0)
        self.check_lay.setSpacing(4)
        root.addWidget(self.check_host)

        self.detail_toggle = secondary_button("상세 실행 로그 보기")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.setChecked(False)
        root.addWidget(self.detail_toggle)
        self.detail_log = QPlainTextEdit()
        self.detail_log.setObjectName("logView")
        self.detail_log.setReadOnly(True)
        self.detail_log.hide()
        root.addWidget(self.detail_log, stretch=1)
        self.detail_toggle.toggled.connect(
            lambda c: (
                self.detail_log.setVisible(c),
                self.detail_toggle.setText("상세 실행 로그 접기" if c else "상세 실행 로그 보기"),
            )
        )
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = secondary_button("중지")
        self.btn_cancel.setFixedHeight(36)
        self.btn_cancel.clicked.connect(self.cancel.emit)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)
        root.addStretch(1)

    def reset_for_run(
        self,
        symptom_title: str,
        *,
        indeterminate: bool = False,
        check_labels: list[str] | None = None,
    ) -> None:
        from app.user_symptoms import HOME_FINDINGS_TITLE

        if symptom_title == HOME_FINDINGS_TITLE:
            self.symptom_lbl.setText(f"점검 대상: {symptom_title}")
        else:
            self.symptom_lbl.setText(f"선택 증상: {symptom_title}" if symptom_title else "")
        self.status.setText("점검을 준비하고 있어요…")
        self.detail_log.clear()
        self.detail_toggle.setChecked(False)
        self.detail_log.hide()
        self._completed = 0
        self._item_labels = list(check_labels or [])
        self._total = len(self._item_labels)
        self._item_states = ["waiting"] * self._total
        while self.check_lay.count():
            item = self.check_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._item_rows = []
        for label in self._item_labels:
            row = QLabel(f"○ 대기 · {label}")
            row.setObjectName("muted")
            row.setWordWrap(True)
            self.check_lay.addWidget(row)
            self._item_rows.append(row)
        if indeterminate or self._total <= 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, self._total)
            self.bar.setValue(0)

    def _refresh_rows(self) -> None:
        marks = {
            "waiting": "○ 대기",
            "running": "● 진행 중",
            "done": "✓ 완료",
            "cancelled": "– 중지됨",
        }
        for i, row in enumerate(self._item_rows):
            st = self._item_states[i] if i < len(self._item_states) else "waiting"
            label = self._item_labels[i] if i < len(self._item_labels) else ""
            row.setText(f"{marks.get(st, '○')} · {label}")
            if st == "running":
                row.setStyleSheet("color: #0260EA; font-weight: 600;")
            elif st == "done":
                row.setStyleSheet("color: #1A7F37;")
            elif st == "cancelled":
                row.setStyleSheet("color: #64748B;")
            else:
                row.setStyleSheet("")

    def set_status(self, text: str) -> None:
        from app.user_info import redact_sensitive_text

        text = redact_sensitive_text(text)
        # Progress labels update status; plain log lines go to detail only
        if text.startswith("진행 중") or text.startswith("점검 중") or "준비" in text[:8]:
            self.status.setText(text)
        if text:
            self.detail_log.appendPlainText(text)

    def set_progress(self, current: int, total: int, label: str = "") -> None:
        """current = completed count (not advanced merely by starting a check)."""
        if total > 0:
            self._total = total
            self.bar.setRange(0, total)
            self.bar.setValue(min(max(current, 0), total))
            running_idx = current  # next item index while a check is in flight
            # Detect start vs complete via label prefix
            starting = label.startswith("진행 중")
            if starting:
                if 0 <= running_idx < len(self._item_states):
                    self._item_states[running_idx] = "running"
                msg = f"점검 중 ({current}/{total})"
                if "·" in label:
                    msg = f"{msg}: {label.split('·', 1)[1].strip()}"
                self.status.setText(msg)
            else:
                self._completed = current
                done_idx = current - 1
                if 0 <= done_idx < len(self._item_states):
                    self._item_states[done_idx] = "done"
                msg = f"점검 완료 ({current}/{total})"
                if label:
                    msg = f"{msg}: {label}"
                self.status.setText(msg)
            self._refresh_rows()
            if label:
                self.detail_log.appendPlainText(self.status.text())
        else:
            self.bar.setRange(0, 0)
            if label:
                self.status.setText(label)
                self.detail_log.appendPlainText(label)

    def mark_remaining_cancelled(self) -> None:
        for i, st in enumerate(self._item_states):
            if st in ("waiting", "running"):
                self._item_states[i] = "cancelled"
        self._refresh_rows()
        self.status.setText("점검이 중지되었어요. 완료되지 않은 항목은 확인하지 못한 상태예요.")


class UserResultPage(QWidget):
    back_home = pyqtSignal()  # legacy alias → choose other symptom
    recheck = pyqtSignal()
    edit_inputs = pyqtSignal()
    choose_other = pyqtSignal()
    save_report = pyqtSignal()
    apply_fix = pyqtSignal(str)
    goto_connect_check = pyqtSignal()  # VPN 연결 문제 검사로 이동
    outcome_resolved = pyqtSignal()
    outcome_unresolved = pyqtSignal()
    outcome_recheck = pyqtSignal()
    request_monitor = pyqtSignal()
    cancel_recovery = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._symptom_id = ""
        self._vpn_state = "unknown"
        self._summary_text = ""
        self._busy = False
        self._action_buttons: list[QPushButton] = []
        self._result_stale = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 8)
        outer.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.btn_recheck_nav = secondary_button("다시 점검하기")
        self.btn_recheck_nav.clicked.connect(self.recheck.emit)
        self.btn_edit_inputs = secondary_button("점검 정보 수정")
        self.btn_edit_inputs.clicked.connect(self.edit_inputs.emit)
        self.btn_choose_other = secondary_button("다른 문제 점검하기")
        self.btn_choose_other.clicked.connect(self.choose_other.emit)
        # Keep btn_back alias for older tests / callers
        self.btn_back = self.btn_choose_other
        top_row.addWidget(self.btn_recheck_nav)
        top_row.addWidget(self.btn_edit_inputs)
        top_row.addWidget(self.btn_choose_other)
        top_row.addStretch(1)
        outer.addLayout(top_row)

        self.stale_banner = QLabel("")
        self.stale_banner.setStyleSheet(
            "color: #B45309; background: #FFFBEB; border: 1px solid #FDE68A; "
            "border-radius: 8px; padding: 8px 12px;"
        )
        self.stale_banner.setWordWrap(True)
        self.stale_banner.hide()
        outer.addWidget(self.stale_banner)

        self.header = page_header("점검 결과", "")
        outer.addWidget(self.header)

        self.outcome_card = make_card()
        self.outcome_card.hide()
        oc = QVBoxLayout(self.outcome_card)
        oc.setContentsMargins(14, 12, 14, 12)
        oc.setSpacing(8)
        self.outcome_title = QLabel("복구 작업이 끝났어요")
        self.outcome_title.setObjectName("cardTitle")
        self.outcome_title.setWordWrap(True)
        oc.addWidget(self.outcome_title)
        self.outcome_hint = QLabel(
            "VPN에 다시 연결해 보고 문제가 해결되었는지 확인해 주세요."
        )
        self.outcome_hint.setObjectName("muted")
        self.outcome_hint.setWordWrap(True)
        oc.addWidget(self.outcome_hint)
        self.reboot_hint = QLabel("")
        self.reboot_hint.setStyleSheet("color: #B45309; font-weight: 600;")
        self.reboot_hint.setWordWrap(True)
        self.reboot_hint.hide()
        oc.addWidget(self.reboot_hint)
        out_row = QHBoxLayout()
        self.btn_resolved = primary_button("문제가 해결되었어요")
        self.btn_resolved.clicked.connect(self.outcome_resolved.emit)
        self.btn_unresolved = secondary_button("아직 문제가 있어요")
        self.btn_unresolved.clicked.connect(self.outcome_unresolved.emit)
        # Top navigation already offers recheck. Keep the signal target for
        # compatibility, but do not show a second recheck button here.
        self.btn_outcome_recheck = secondary_button("다시 점검하기")
        self.btn_outcome_recheck.clicked.connect(self.outcome_recheck.emit)
        self.btn_outcome_recheck.hide()
        out_row.addWidget(self.btn_resolved)
        out_row.addWidget(self.btn_unresolved)
        oc.addLayout(out_row)
        outer.addWidget(self.outcome_card)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        wrapper = QWidget()
        w_lay = QHBoxLayout(wrapper)
        w_lay.setContentsMargins(0, 0, 0, 0)
        host = QWidget()
        host.setMaximumWidth(960)
        self.body = QVBoxLayout(host)
        self.body.setSpacing(10)
        self.body.setContentsMargins(0, 0, 8, 0)
        w_lay.addWidget(host, stretch=1)
        scroll.setWidget(wrapper)
        outer.addWidget(scroll, stretch=3)

        # Console outlives body rebuilds: never parent it under a widget that
        # _clear_body() will deleteLater(). Park it on a hidden keeper owned by this page.
        self._console_keeper = QWidget(self)
        self._console_keeper.hide()
        self.console = QPlainTextEdit(self._console_keeper)
        self.console.setObjectName("logView")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(100)
        self.console.setMaximumHeight(160)
        self.console.hide()
        self.run_state_badge = QLabel("대기 중")
        self.run_state_badge.setObjectName("healthPending")
        self.run_state_badge.hide()

        self._action_cards: dict[str, QFrame] = {}
        self._progress_action = ""
        self._progress_state = ""
        self._progress_active = False
        self._progress_cancel_requested = False
        self._build_progress_panel()

        # Compatibility hooks used by main_window set_busy
        self.btn_recheck = secondary_button("다시 점검하기")
        self.btn_recheck.hide()
        self.btn_save = secondary_button("기술지원 자료 저장")
        self.btn_save.hide()

    def _build_progress_panel(self) -> None:
        """Progress area shown inside the recovery card while a task runs."""
        panel = QFrame(self._console_keeper)
        panel.setObjectName("recoveryProgress")
        panel.setStyleSheet(
            "QFrame#recoveryProgress { background: #F4F8FC; border: 1px solid #B8D4F0; border-radius: 8px; }"
        )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        self.progress_title = QLabel("")
        self.progress_title.setObjectName("cardTitle")
        self.progress_title.setWordWrap(True)
        lay.addWidget(self.progress_title)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(10)
        lay.addWidget(self.progress_bar)
        self.progress_step = QLabel("")
        self.progress_step.setWordWrap(True)
        lay.addWidget(self.progress_step)
        self.progress_hint = QLabel("")
        self.progress_hint.setObjectName("muted")
        self.progress_hint.setWordWrap(True)
        lay.addWidget(self.progress_hint)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.progress_log_toggle = secondary_button("상세 실행 로그 보기")
        self.progress_log_toggle.setCheckable(True)
        self.progress_log_toggle.toggled.connect(self._toggle_progress_log)
        row.addWidget(self.progress_log_toggle)
        row.addStretch(1)
        self.progress_cancel = secondary_button("작업 중지")
        self.progress_cancel.clicked.connect(self._request_progress_cancel)
        self.progress_cancel.hide()
        row.addWidget(self.progress_cancel)
        lay.addLayout(row)
        self.progress_log = QPlainTextEdit()
        self.progress_log.setObjectName("logView")
        self.progress_log.setReadOnly(True)
        self.progress_log.setMinimumHeight(90)
        self.progress_log.setMaximumHeight(150)
        self.progress_log.hide()
        lay.addWidget(self.progress_log)
        panel.hide()
        self.progress_panel = panel

    def _toggle_progress_log(self, checked: bool) -> None:
        self.progress_log.setVisible(checked)
        self.progress_log_toggle.setText("상세 실행 로그 접기" if checked else "상세 실행 로그 보기")

    def _request_progress_cancel(self) -> None:
        self._progress_cancel_requested = True
        self.progress_cancel.setEnabled(False)
        self.set_recovery_progress("stopping", cancelable=False)
        self.cancel_recovery.emit()

    def _park_progress_panel(self) -> None:
        parent = self.progress_panel.parentWidget()
        if parent is not None and parent is not self._console_keeper:
            lay = parent.layout()
            if lay is not None:
                lay.removeWidget(self.progress_panel)
        self.progress_panel.setParent(self._console_keeper)
        self.progress_panel.hide()

    def _place_progress_panel(self) -> None:
        if not self._progress_active and not self._progress_state:
            self._park_progress_panel()
            return
        if (
            not self._progress_active
            and not self.outcome_card.isHidden()
            and self._progress_action not in ("support_pack",)
        ):
            # The post-recovery outcome card already reports the finished state.
            self._park_progress_panel()
            return
        self._park_progress_panel()
        card = self._action_cards.get(self._progress_action)
        if card is not None and card.layout() is not None:
            card_layout = card.layout()
            outer = getattr(card, "_progress_host", None)
            if outer is not None:
                outer.addWidget(self.progress_panel)
            else:
                card_layout.addWidget(self.progress_panel)
        else:
            index = self.body.count()
            for i in range(self.body.count()):
                widget = self.body.itemAt(i).widget()
                if isinstance(widget, QPushButton) and widget.text().startswith("상세 점검 결과"):
                    index = i
                    break
            self.body.insertWidget(index, self.progress_panel)
        self.progress_panel.setParent(self.progress_panel.parentWidget())
        self.progress_panel.show()

    def begin_recovery_progress(
        self,
        action_id: str,
        title: str,
        *,
        state: str = "running",
        cancelable: bool = False,
    ) -> None:
        self._progress_action = action_id
        self._progress_active = True
        self._progress_cancel_requested = False
        self.progress_log.clear()
        self.progress_log_toggle.setChecked(False)
        self.progress_step.setText(f"현재 작업: {title}")
        self.progress_step.show()
        self.progress_cancel.setEnabled(True)
        self.set_recovery_progress(state, cancelable=cancelable)

    def set_recovery_progress(
        self,
        state: str,
        *,
        step: str = "",
        cancelable: bool | None = None,
        finished: bool = False,
    ) -> None:
        if self._progress_cancel_requested and not finished and state in ("running", "precheck", "collecting", "recheck"):
            state = "stopping"
        title, hint = _PROGRESS_TEXT.get(state, _PROGRESS_TEXT["unknown"])
        if self._progress_action in ("collect_logs", "support_pack"):
            if state == "running":
                title, hint = _PROGRESS_TEXT["collecting"]
            elif state == "done":
                title, hint = _PROGRESS_TEXT["collect_done"]
            elif state == "failed":
                title, hint = _PROGRESS_TEXT["collect_failed"]
            elif state == "partial":
                # The support ZIP exists here. Other collections leave separate files.
                packed = self._progress_action == "support_pack"
                title, hint = _PROGRESS_TEXT["pack_partial" if packed else "collect_partial"]
            elif state == "unconfirmed":
                title, hint = _PROGRESS_TEXT["pack_unconfirmed"]
            elif state == "cancelled":
                title = "기술지원 자료 수집 중지"
                hint = "자료 수집이 중지되었어요. 필요하면 다시 저장할 수 있어요."
        self._progress_state = state
        self.progress_title.setText(title)
        self._sync_action_button_labels()
        self.progress_hint.setText(hint)
        if step:
            self.progress_step.setText(f"현재 단계: {step}")
        if finished:
            self._progress_active = False
            self.progress_bar.hide()
            self.progress_cancel.hide()
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
            if cancelable is not None:
                self.progress_cancel.setVisible(cancelable and not self._progress_cancel_requested)
        self._place_progress_panel()

    def show_saved_location(self, path: str) -> None:
        """Replace the last step with the saved location. Nothing was saved without a path."""
        from app.dialogs import wrap_path

        self.progress_step.setText(f"저장 위치: {wrap_path(path)}" if path else "")
        self.progress_step.setVisible(bool(path))

    def append_progress_log(self, text: str) -> None:
        if text and (self._progress_active or self._progress_state):
            from app.user_info import redact_sensitive_text

            self.progress_log.appendPlainText(redact_sensitive_text(text))

    def _sync_action_button_labels(self) -> None:
        active = self._progress_active and self._progress_state in (
            "precheck",
            "running",
            "collecting",
            "recheck",
            "stopping",
        )
        for btn in self._action_buttons:
            action_id = btn.property("action_id")
            idle = btn.property("idle_text")
            if not action_id or not idle:
                continue
            if active and action_id == self._progress_action:
                btn.setText("자료 수집 중" if action_id in ("collect_logs", "support_pack") else "복구 중")
                btn.setEnabled(False)
            else:
                btn.setText(str(idle))
                if not self._busy:
                    btn.setEnabled(True)

    def clear_recovery_progress(self) -> None:
        self._progress_active = False
        self._progress_state = ""
        self._progress_action = ""
        self._progress_cancel_requested = False
        self._park_progress_panel()
        self._sync_action_button_labels()

    def _park_console(self) -> None:
        """Detach console from any transient layout/parent before body teardown."""
        parent = self.console.parentWidget()
        if parent is not None and parent is not self._console_keeper:
            lay = parent.layout()
            if lay is not None:
                lay.removeWidget(self.console)
        self.console.setParent(self._console_keeper)
        self.console.hide()

    def _attach_console(self, host_layout: QVBoxLayout) -> None:
        """Place console into a detail layout without transferring ownership of lifetime."""
        self._park_console()
        host_layout.addWidget(self.console)
        self.console.hide()

    def _clear_body(self) -> None:
        self._park_console()
        self._park_progress_panel()
        self._action_cards.clear()
        self._action_buttons.clear()
        while self.body.count():
            item = self.body.takeAt(0)
            w = item.widget()
            if w is None:
                continue
            # Never schedule the permanent console for deletion.
            if w is self.console or w is self._console_keeper:
                continue
            # Keep the widget owned by its parent until deferred deletion runs.
            w.hide()
            w.deleteLater()

    def reset_for_new_session(self) -> None:
        """Home '새로 시작' — clear dynamic result UI and execution log."""
        self.hide_post_recovery_outcome()
        self.clear_recovery_progress()
        self._clear_body()
        self.console.clear()
        self.set_run_state("idle")
        self._symptom_id = ""
        self._vpn_state = "unknown"
        self._result_stale = False
        self.stale_banner.hide()
        self.header.title_label.setText("진단 결과")  # type: ignore[attr-defined]
        self.header.subtitle_label.setText("")  # type: ignore[attr-defined]
        self.header.subtitle_label.setVisible(False)  # type: ignore[attr-defined]

    def _make_action_card(
        self,
        spec: RecoveryActionSpec,
        reason: str = "",
        primary: bool = False,
    ) -> QFrame:
        card = make_card()
        outer = QVBoxLayout(card)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(12)
        outer.addLayout(row)
        card._progress_host = outer  # type: ignore[attr-defined]
        self._action_cards[spec.id] = card
        left = QVBoxLayout()
        left.setSpacing(3)
        title = QLabel(spec.title)
        title.setObjectName("cardTitle")
        left.addWidget(title)
        if reason and reason not in self._summary_text and f"‘{spec.title}’" not in self._summary_text:
            r_lbl = QLabel(reason)
            r_lbl.setStyleSheet("color: #0260EA; font-weight: 600;")
            r_lbl.setWordWrap(True)
            left.addWidget(r_lbl)
        desc = QLabel(spec.description)
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        left.addWidget(desc)
        from app.user_symptoms import recovery_caution

        caution = recovery_caution(spec, self._vpn_state)
        if caution:
            caut = QLabel(f"주의: {caution}")
            caut.setObjectName("muted")
            caut.setWordWrap(True)
            left.addWidget(caut)
        row.addLayout(left, stretch=1)
        if spec.id == "collect_logs":
            btn = primary_button("자료 수집 시작") if primary else secondary_button("자료 수집")
        else:
            btn = primary_button("복구 시작") if primary else secondary_button("실행")
        btn.setMinimumWidth(92)
        btn.setProperty("action_id", spec.id)
        btn.setProperty("idle_text", btn.text())
        btn.setEnabled(not self._busy)
        btn.clicked.connect(lambda _=False, aid=spec.id: self.apply_fix.emit(aid))
        self._action_buttons.append(btn)
        self._sync_action_button_labels()
        row.addWidget(btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        return card

    def show_post_recovery_outcome(self, *, reboot_needed: bool = False) -> None:
        self.outcome_card.show()
        if reboot_needed:
            # The outcome body already tells the user to restart the PC.
            self.reboot_hint.hide()
        else:
            self.reboot_hint.hide()

    def hide_post_recovery_outcome(self) -> None:
        self.outcome_card.hide()
        self.reboot_hint.hide()

    def _hero(self, title: str, body: str) -> QFrame:
        card = make_card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        t.setStyleSheet("font-size: 16px; font-weight: 700;")
        t.setWordWrap(True)
        lay.addWidget(t)
        b = QLabel(body)
        b.setWordWrap(True)
        lay.addWidget(b)
        return card

    def _add_primary_actions(self, *buttons: QPushButton) -> None:
        # Stack full-width buttons so they share the width and side margins of
        # the "상세 점검 결과 보기" button placed directly in the body.
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        for btn in buttons:
            btn.setMinimumHeight(_FULL_WIDTH_BUTTON_HEIGHT)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            if btn.property("role") == "primary" or btn.text() == "기술지원 자료 저장":
                self._action_buttons.append(btn)
            column.addWidget(btn)
        wrap = QWidget()
        wrap.setLayout(column)
        self.body.addWidget(wrap)

    def show_report(
        self,
        report: DiagnosisReport,
        *,
        preserve_console: bool = False,
        show_outcome: bool = False,
        reboot_needed: bool = False,
        before_report: DiagnosisReport | None = None,
        blocked_actions: set[str] | frozenset[str] | None = None,
        post_check_completed: bool = False,
        advice_enabled: bool = True,
        recovery_scope: frozenset[str] | None = None,
        recovery_action: str = "",
        recovery_outcome: str = "",
    ) -> None:
        self._symptom_id = report.symptom_id
        from app.user_symptoms import vpn_connection_state

        self._vpn_state = vpn_connection_state(report)
        self._result_stale = False
        self.stale_banner.hide()
        self._clear_body()

        sym_for_nav = get_symptom(report.symptom_id)
        needs_edit = bool(
            sym_for_nav
            and (
                getattr(sym_for_nav, "needs_vpn_link_question", False)
                or getattr(sym_for_nav, "needs_internal_target", False)
                or getattr(sym_for_nav, "needs_access_path", False)
            )
        )
        self.btn_edit_inputs.setVisible(needs_edit)

        show_followup = bool(show_outcome or preserve_console)
        if show_followup:
            self.show_post_recovery_outcome(reboot_needed=reboot_needed)
        else:
            self.hide_post_recovery_outcome()
            self.outcome_hint.setText("VPN에 다시 연결해 보고 문제가 해결되었는지 확인해 주세요.")

        self.header.title_label.setText(report.symptom_title)  # type: ignore[attr-defined]
        self.header.subtitle_label.setText("")  # type: ignore[attr-defined]
        self.header.subtitle_label.setVisible(False)  # type: ignore[attr-defined]

        kind = classify_result_kind(report, after_recovery=post_check_completed)
        from app.judgment import CaseJudgment, compare_reports, judge

        case = getattr(report, "judgment", None)
        if blocked_actions or not isinstance(case, CaseJudgment) or not advice_enabled:
            case = judge(report, blocked_actions=blocked_actions)
            if not advice_enabled:
                case.advice = []
            report.judgment = case
        if recovery_scope is not None and isinstance(case, CaseJudgment):
            case.advice = [item for item in case.advice if item.action_id in recovery_scope]
            report.judgment = case
        self._summary_text = case.user_summary if show_followup is False else ""
        issue_items = [r for r in report.results if r.status == "pc_issue"]
        warn_items = [r for r in report.results if r.status == "suspect"]
        admin_items = [r for r in report.results if r.status == "needs_admin"]
        skip_items = [r for r in report.results if r.status == "skip"]
        unknown_items = [r for r in report.results if r.status == "unknown"]
        ok_items = [r for r in report.results if r.status == "ok"]
        info_items = [r for r in report.results if r.status == "info"]

        rec_pairs = list(case.advice_pairs)

        remaining = bool(case.has_relevant_abnormal) or any(
            r.status == "unknown" for r in report.results
        )
        if post_check_completed and before_report is not None and not report.cancelled:
            deltas = compare_reports(before_report, report)
            if any(
                d["after"] in ("pc_issue", "suspect", "unknown") and d["change"] != "resolved"
                for d in deltas
            ):
                remaining = True
        device_ok = any(
            r.id == "wan_miniport_hint" and r.status == "ok" for r in report.results
        )
        if show_followup:
            title, body = post_recovery_message(
                symptom_id=report.symptom_id,
                action_id=recovery_action,
                outcome="cancelled" if getattr(report, "cancelled", False) else recovery_outcome,
                post_check_completed=post_check_completed,
                reboot_needed=reboot_needed,
                remaining=remaining,
                device_ok=device_ok,
            )
            self.outcome_title.setText(title)
            self.outcome_hint.setText(body)
            if recovery_action == "collect_logs" or reboot_needed or recovery_outcome in (
                "reboot_needed",
                "partial_reboot",
            ):
                self.btn_resolved.hide()
                self.btn_unresolved.hide()
            else:
                self.btn_resolved.show()
                self.btn_unresolved.show()

        vpn_gate = any(str(r.facts.get("vpn_gate") or "") for r in report.results)
        only_collect = bool(rec_pairs) and all(spec.id == "collect_logs" for spec, _ in rec_pairs)

        # —— Scenario hero ——
        if show_followup and not post_check_completed and kind != "E":
            # Before the automatic recheck, the previous diagnosis is not the
            # current result. The outcome card above carries the recovery status.
            if rec_pairs and not reboot_needed:
                only_collect_pending = all(spec.id == "collect_logs" for spec, _ in rec_pairs)
                sec = QLabel(
                    "기술지원 자료 수집" if only_collect_pending else "추가로 진행할 수 있는 방법"
                )
                sec.setObjectName("cardTitle")
                self.body.addWidget(sec)
                for spec, reason in rec_pairs:
                    self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
            if not (rec_pairs and all(spec.id == "collect_logs" for spec, _ in rec_pairs)):
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(save_btn)
        elif kind == "A":
            title = "확인이 필요한 문제가 있어요"
            self.body.addWidget(self._hero(title, case.user_summary))
            if vpn_gate and report.symptom_id != "post_disconnect_net":
                connect_btn = primary_button("VPN 연결 문제 검사하기")
                connect_btn.clicked.connect(self.goto_connect_check.emit)
                self._add_primary_actions(connect_btn)
            if rec_pairs:
                sec = QLabel("기술지원 자료 수집" if only_collect else "지금 할 수 있는 해결 방법")
                sec.setObjectName("cardTitle")
                self.body.addWidget(sec)
                for spec, reason in rec_pairs:
                    self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
            if not vpn_gate and not only_collect:
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(save_btn)

        elif kind == "C":
            why = admin_items[0].user_detail if admin_items else report.summary()
            auth_symptom = report.symptom_id in ("auth_fail", "login_page_fail")
            if auth_symptom:
                guidance = (
                    " 로그인 문제는 계정이나 인증 설정과 관련될 수 있어 이 프로그램에서 바로 바꾸기 어려워요. "
                    "오류 화면을 캡처해 두고, 기술지원 자료를 저장해 담당자에게 전달해 주세요."
                )
            else:
                guidance = (
                    " 계정, 회사 설정 또는 서버 상태와 관련될 수 있어 담당자의 확인이 필요해요. "
                    "기술지원 자료를 저장해 담당자에게 전달해 주세요."
                )
            self.body.addWidget(
                self._hero("담당자 확인이 필요해요", why + guidance)
            )
            save_btn = primary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        elif kind == "X":
            self.body.addWidget(
                self._hero(
                    "점검이 중지되었어요",
                    case.user_summary,
                )
            )
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        elif kind == "D":
            miss = skip_items[0].user_detail if skip_items else "점검에 필요한 정보가 없어요."
            self.body.addWidget(
                self._hero(
                    "확인에 필요한 정보가 없어요",
                    miss
                    + " 위쪽의 ‘점검 정보 수정’에서 필요한 정보를 입력한 뒤 다시 점검해 주세요.",
                )
            )
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        elif kind == "Q":
            miss = unknown_items[0].user_detail if unknown_items else ""
            self.body.addWidget(
                self._hero(
                    "일부 항목을 확인하지 못했어요",
                    (miss + " " if miss and miss != "일부 항목을 확인하지 못했어요." else "")
                    + "확인하지 못한 항목은 정상인지 알 수 없어요. "
                    "잠시 후 위쪽의 ‘다시 점검하기’를 눌러 다시 확인해 주세요. "
                    "계속 확인되지 않으면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
                )
            )
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        elif kind == "S":
            if vpn_gate and report.symptom_id == "post_disconnect_net":
                self.body.addWidget(
                    self._hero(
                        "VPN 연결 상태를 확인한 뒤 다시 점검해 주세요",
                        case.user_summary,
                    )
                )
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(save_btn)
            elif vpn_gate:
                self.body.addWidget(
                    self._hero(
                        "VPN 연결 후 다시 점검해 주세요",
                        case.user_summary,
                    )
                )
                connect_btn = primary_button("VPN 연결 문제 검사하기")
                connect_btn.clicked.connect(self.goto_connect_check.emit)
                self._add_primary_actions(connect_btn)
            else:
                self.body.addWidget(
                    self._hero(
                        "일부 항목을 점검하지 못했어요",
                        case.user_summary,
                    )
                )
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(save_btn)

        elif kind == "E":
            # The outcome card above already explains the recovery result.
            if rec_pairs:
                only_collect_e = all(spec.id == "collect_logs" for spec, _ in rec_pairs)
                sec = QLabel("기술지원 자료 수집" if only_collect_e else "추가로 진행할 수 있는 방법")
                sec.setObjectName("cardTitle")
                self.body.addWidget(sec)
                for spec, reason in rec_pairs:
                    self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
            if not (rec_pairs and all(spec.id == "collect_logs" for spec, _ in rec_pairs)):
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(save_btn)

        else:
            # N — checks ran and showed no abnormal observation.
            self.body.addWidget(
                self._hero(
                    "이번 점검에서는 문제가 확인되지 않았어요",
                    case.user_summary.strip()
                    + " 이번에 점검한 항목에 대한 결과예요."
                    + (
                        " 초기화 중 멈춤은 VPN 서버 접속, 인증, 정책, 터널 수립까지 이 점검만으로 확인하지 못할 수 있어요."
                        if report.symptom_id == "stuck_initializing"
                        else ""
                    ),
                )
            )
            actions: list[QPushButton] = []
            if report.symptom_id == "disconnect_reconnect":
                mon = primary_button("VPN 연결 상태 추가 점검")
                mon.clicked.connect(self.request_monitor.emit)
                actions.append(mon)
            save_btn = primary_button("기술지원 자료 저장") if not actions else secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            actions.append(save_btn)
            self._add_primary_actions(*actions)

        # —— Collapsed technical detail ——
        counts = report.counts()
        detail_toggle = secondary_button("상세 점검 결과 보기")
        detail_toggle.setCheckable(True)
        detail_toggle.setMinimumHeight(_FULL_WIDTH_BUTTON_HEIGHT)
        detail_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        detail_host = QWidget()
        detail_host.hide()
        dl = QVBoxLayout(detail_host)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(8)

        strip = QLabel(
            f"정상 {counts.get('ok', 0)} · 오류 {counts.get('fail', 0)} · "
            f"추가 확인 {counts.get('warn', 0)} · 확인 불가 {counts.get('unknown', 0)} · "
            f"미검사 {counts.get('skip', 0)} · 담당자 {counts.get('needs_admin', 0)}"
        )
        strip.setObjectName("muted")
        dl.addWidget(strip)

        allowed = {spec.id for spec, _reason in rec_pairs}

        def _add_rows(title: str, rows: list[CheckResult]) -> None:
            if not rows:
                return
            sec = QLabel(title)
            sec.setObjectName("cardTitle")
            dl.addWidget(sec)
            for r in rows:
                dl.addWidget(_ExpandableDiagRow(r, allowed_actions=allowed))

        _add_rows("오류", issue_items)
        _add_rows("추가 확인", warn_items)
        _add_rows("담당자 확인", admin_items)
        _add_rows("확인 불가", unknown_items)
        _add_rows("미검사", skip_items)
        _add_rows("정상", ok_items)
        _add_rows("참고", info_items)

        log_toggle = secondary_button("실행 로그 보기")
        log_toggle.setCheckable(True)
        log_toggle.setMinimumHeight(_FULL_WIDTH_BUTTON_HEIGHT)
        dl.addWidget(log_toggle)
        self._attach_console(dl)
        log_toggle.toggled.connect(
            lambda c: (
                self.console.setVisible(c),
                log_toggle.setText("실행 로그 접기" if c else "실행 로그 보기"),
            )
        )

        self.body.addWidget(detail_toggle)
        self.body.addWidget(detail_host)
        self._place_progress_panel()

        def _dtog(checked: bool) -> None:
            detail_host.setVisible(checked)
            detail_toggle.setText("상세 점검 결과 접기" if checked else "상세 점검 결과 보기")

        detail_toggle.toggled.connect(_dtog)
        self.body.addStretch(1)

        # Console content
        if preserve_console:
            self.append_log(f"===== [복구 후 다시 점검] {report.symptom_title} =====")
        else:
            self.console.clear()
            self.append_log(f"[진단 시작] {report.symptom_title}")
        for r in report.results:
            if r.status == "info" and r.id.endswith("_hint"):
                continue
            tag = {
                "ok": "OK",
                "suspect": "WARN",
                "pc_issue": "ERROR",
                "unknown": "UNKNOWN",
                "needs_admin": "CONTACT",
                "skip": "SKIP",
                "info": "INFO",
            }.get(r.status, r.status.upper())
            self.append_log(f"[{tag}] {r.user_label}: {r.user_detail}")

        if getattr(report, "cancelled", False):
            self.append_log("[중지] 남은 점검 항목을 중단했어요.")
            self.set_run_state("cancelled")
        elif preserve_console:
            if counts.get("fail", 0) == 0 and counts.get("warn", 0) == 0 and counts.get("unknown", 0) == 0:
                self.append_log("[다시 점검] 다시 점검한 결과에서는 문제가 확인되지 않았어요. VPN을 사용해 확인해 주세요.")
                self.set_run_state("resolved")
            else:
                self.append_log("[추가 확인 필요] 다시 점검한 결과에 확인이 필요한 항목이 있어요.")
                self.set_run_state("needs_check")
        else:
            self.append_log(f"[완료] {report.headline()}")
            self.set_run_state("idle")

    def append_log(self, text: str) -> None:
        from app.user_info import redact_sensitive_text

        self.console.appendPlainText(redact_sensitive_text(text))

    def set_run_state(self, state: str) -> None:
        text, obj = _RUN_STATE_UI.get(state, _RUN_STATE_UI["idle"])
        self.run_state_badge.setText(text)
        self.run_state_badge.setObjectName(obj)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in self._action_buttons:
            btn.setEnabled(not busy)
        for btn in (
            self.btn_recheck_nav,
            self.btn_edit_inputs,
            self.btn_choose_other,
            self.btn_recheck,
            self.btn_save,
            self.btn_resolved,
            self.btn_unresolved,
            self.btn_outcome_recheck,
        ):
            btn.setEnabled(not busy)
        if busy:
            self.set_run_state("running")

    @property
    def result_stale(self) -> bool:
        return self._result_stale

    def mark_inputs_dirty(self) -> None:
        """Inputs changed after this result — do not treat as current diagnosis."""
        self._result_stale = True
        self.stale_banner.setText(
            "점검 정보가 바뀌었어요. 아래 결과는 바뀌기 전 정보로 확인한 내용이에요. "
            "위쪽의 ‘다시 점검하기’를 눌러 다시 확인해 주세요."
        )
        self.stale_banner.show()

    @property
    def symptom_id(self) -> str:
        return self._symptom_id
