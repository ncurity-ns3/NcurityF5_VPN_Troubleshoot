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
    "partial": ("부분 완료", "healthWarn"),
    "partial_reboot": ("부분 실패 · 재부팅 필요", "healthBad"),
    "mandatory_failed": ("마무리 복구 실패", "healthBad"),
    "failed": ("실패", "healthBad"),
    "cancelled": ("중지됨", "healthWarn"),
    "reboot_needed": ("재부팅 필요", "healthWarn"),
    "recheck_failed": ("재검사 실패", "healthWarn"),
    "needs_check": ("복구 작업 완료 · 추가 확인 필요", "healthWarn"),
}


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
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        card = make_card()
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(8)
        self.header = page_header("점검 진행 중", "선택한 증상을 확인하고 있습니다.")
        card_lay.addWidget(self.header)
        self.symptom_lbl = QLabel("")
        self.symptom_lbl.setObjectName("cardTitle")
        self.symptom_lbl.setWordWrap(True)
        card_lay.addWidget(self.symptom_lbl)
        self.status = QLabel("준비하고 있습니다…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        card_lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFormat("%v / %m")
        card_lay.addWidget(self.bar)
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
        self.btn_cancel.clicked.connect(self.cancel.emit)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

    def reset_for_run(
        self,
        symptom_title: str,
        *,
        indeterminate: bool = False,
        check_labels: list[str] | None = None,
    ) -> None:
        self.symptom_lbl.setText(f"선택 증상: {symptom_title}" if symptom_title else "")
        self.status.setText("준비하고 있습니다…")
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
        self.status.setText("중지되었습니다. 완료되지 않은 항목은 정상 완료로 표시하지 않습니다.")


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

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._symptom_id = ""
        self._busy = False
        self._action_buttons: list[QPushButton] = []
        self._result_stale = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 14)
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

        self.header = page_header("진단 결과", "")
        outer.addWidget(self.header)

        self.outcome_card = make_card()
        self.outcome_card.hide()
        oc = QVBoxLayout(self.outcome_card)
        oc.setContentsMargins(14, 12, 14, 12)
        oc.setSpacing(8)
        self.outcome_title = QLabel("복구 작업이 끝났습니다")
        self.outcome_title.setObjectName("cardTitle")
        oc.addWidget(self.outcome_title)
        self.outcome_hint = QLabel(
            "프로그램의 복구 완료와 실제 VPN 문제 해결은 다를 수 있습니다. "
            "VPN에서 다시 연결해 본 뒤 아래를 선택해 주세요."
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
        self.btn_unresolved = secondary_button("아직 문제가 발생해요")
        self.btn_unresolved.clicked.connect(self.outcome_unresolved.emit)
        self.btn_outcome_recheck = secondary_button("다시 점검하기")
        self.btn_outcome_recheck.clicked.connect(self.outcome_recheck.emit)
        out_row.addWidget(self.btn_resolved)
        out_row.addWidget(self.btn_unresolved)
        out_row.addWidget(self.btn_outcome_recheck)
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

        # Compatibility hooks used by main_window set_busy
        self.btn_recheck = secondary_button("다시 점검하기")
        self.btn_recheck.hide()
        self.btn_save = secondary_button("기술지원 자료 저장")
        self.btn_save.hide()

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
        self._action_buttons.clear()
        while self.body.count():
            item = self.body.takeAt(0)
            w = item.widget()
            if w is None:
                continue
            # Never schedule the permanent console for deletion.
            if w is self.console or w is self._console_keeper:
                continue
            w.deleteLater()

    def reset_for_new_session(self) -> None:
        """Home '새로 시작' — clear dynamic result UI and execution log."""
        self.hide_post_recovery_outcome()
        self._clear_body()
        self.console.clear()
        self.set_run_state("idle")
        self._symptom_id = ""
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
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(3)
        title = QLabel(spec.title)
        title.setObjectName("cardTitle")
        left.addWidget(title)
        if reason:
            reason_prefix = (
                "자료 수집이 필요한 이유: " if spec.id == "collect_logs" else "이 작업이 필요한 이유: "
            )
            r_lbl = QLabel(f"{reason_prefix}{reason}")
            r_lbl.setStyleSheet("color: #0260EA; font-weight: 600;")
            r_lbl.setWordWrap(True)
            left.addWidget(r_lbl)
        desc = QLabel(spec.description)
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        left.addWidget(desc)
        if spec.caution:
            caut = QLabel(f"주의: {spec.caution}")
            caut.setObjectName("muted")
            caut.setWordWrap(True)
            left.addWidget(caut)
        row.addLayout(left, stretch=1)
        if spec.id == "collect_logs":
            btn = primary_button("자료 수집 시작") if primary else secondary_button("자료 수집")
        else:
            btn = primary_button("복구 시작") if primary else secondary_button("실행")
        btn.setMinimumWidth(92)
        btn.setEnabled(not self._busy)
        btn.clicked.connect(lambda _=False, aid=spec.id: self.apply_fix.emit(aid))
        self._action_buttons.append(btn)
        row.addWidget(btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        return card

    def show_post_recovery_outcome(self, *, reboot_needed: bool = False) -> None:
        self.outcome_card.show()
        if reboot_needed:
            self.reboot_hint.setText(
                "재부팅이 필요합니다. PC를 다시 시작한 뒤 VPN 연결을 확인해 주세요."
            )
            self.reboot_hint.show()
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
        row = QHBoxLayout()
        row.setSpacing(10)
        for btn in buttons:
            btn.setMinimumHeight(42)
            if btn.property("role") == "primary":
                self._action_buttons.append(btn)
            row.addWidget(btn, stretch=1)
        wrap = QWidget()
        wrap.setLayout(row)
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
    ) -> None:
        self._symptom_id = report.symptom_id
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
            if post_check_completed:
                self.outcome_title.setText("복구 작업 후 재점검이 끝났습니다")
            elif reboot_needed:
                self.outcome_title.setText("재부팅 후 상태를 다시 확인해 주세요")
            else:
                self.outcome_title.setText("VPN 연결을 다시 확인한 뒤 선택해 주세요")
        else:
            self.hide_post_recovery_outcome()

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
        issue_items = [r for r in report.results if r.status == "pc_issue"]
        warn_items = [r for r in report.results if r.status == "suspect"]
        admin_items = [r for r in report.results if r.status == "needs_admin"]
        skip_items = [r for r in report.results if r.status == "skip"]
        unknown_items = [r for r in report.results if r.status == "unknown"]
        ok_items = [r for r in report.results if r.status == "ok"]
        info_items = [r for r in report.results if r.status == "info"]

        rec_pairs = list(case.advice_pairs)

        if post_check_completed and before_report is not None and not report.cancelled:
            deltas = compare_reports(before_report, report)
            resolved = [d for d in deltas if d["change"] == "resolved"]
            unresolved = [
                d
                for d in deltas
                if d["after"] in ("pc_issue", "suspect", "unknown") and d["change"] != "resolved"
            ]
            bits = [
                "복구 명령이 끝난 것과 증상이 해결된 것은 다릅니다. "
                "검사 값만으로 해결을 확정하지 않습니다."
            ]
            if resolved:
                bits.append("상태가 정상으로 바뀐 항목: " + ", ".join(d["label"] for d in resolved[:4]))
            inconclusive = [d for d in deltas if d["change"] == "inconclusive"]
            if inconclusive:
                bits.append(
                    "확인만 된 항목(해결로 보지 않음): " + ", ".join(d["label"] for d in inconclusive[:4])
                )
            if unresolved:
                bits.append("아직 남은 항목: " + ", ".join(d["label"] for d in unresolved[:4]))
                bits.append("같은 복구를 반복하지 않습니다. 증상이 계속되면 기술지원 자료를 저장해 주세요.")
            if not resolved and not unresolved:
                bits.append("비교할 검사 항목 변화가 없습니다. VPN에서 실제로 연결해 확인해 주세요.")
            self.outcome_hint.setText(" ".join(bits))

        vpn_gate = any(str(r.facts.get("vpn_gate") or "") for r in report.results)
        only_collect = bool(rec_pairs) and all(spec.id == "collect_logs" for spec, _ in rec_pairs)

        # —— Scenario hero ——
        if kind == "A":
            title = (
                "확인된 문제가 있습니다"
                if case.cause_confirmed
                else "점검에서 확인된 내용이 있습니다"
            )
            self.body.addWidget(self._hero(title, case.user_summary))
            if vpn_gate:
                connect_btn = primary_button("VPN 연결 문제 검사하기")
                connect_btn.clicked.connect(self.goto_connect_check.emit)
                recheck_btn = secondary_button("VPN 연결 후 다시 점검")
                recheck_btn.clicked.connect(self.recheck.emit)
                self._add_primary_actions(connect_btn, recheck_btn)
            if rec_pairs:
                sec = QLabel("권장 자료 수집" if only_collect else "권장 해결 방법")
                sec.setObjectName("cardTitle")
                self.body.addWidget(sec)
                for spec, reason in rec_pairs:
                    self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
            elif case.has_relevant_abnormal and not vpn_gate:
                note = QLabel(
                    "지금 바로 실행할 안전한 복구가 없습니다. "
                    "다시 점검하거나 기술지원 자료를 저장해 주세요."
                )
                note.setObjectName("muted")
                note.setWordWrap(True)
                self.body.addWidget(note)
            if not vpn_gate:
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                recheck_btn = secondary_button("다시 점검하기")
                recheck_btn.clicked.connect(self.recheck.emit)
                self._add_primary_actions(save_btn, recheck_btn)

        elif kind == "C":
            why = admin_items[0].user_detail if admin_items else report.summary()
            auth_symptom = report.symptom_id in ("auth_fail", "login_page_fail")
            if auth_symptom:
                guidance = (
                    "\n\n비밀번호나 OTP는 이 프로그램에 입력하지 마세요. "
                    "오류 화면을 캡처하고 진단 자료를 저장해 담당자에게 전달해 주세요."
                )
            else:
                guidance = (
                    "\n\nPC에서 직접 확인하기 어려운 계정·정책·서버 설정일 수 있습니다. "
                    "진단 자료를 저장해 고객사 VPN 담당자에게 전달해 주세요."
                )
            self.body.addWidget(
                self._hero("고객사 VPN 담당자 확인이 필요해요", why + guidance)
            )
            save_btn = primary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        elif kind == "X":
            self.body.addWidget(
                self._hero(
                    "진단이 중지되었습니다",
                    case.user_summary,
                )
            )
            recheck_btn = primary_button("다시 점검하기")
            recheck_btn.clicked.connect(self.recheck.emit)
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(recheck_btn, save_btn)

        elif kind == "D":
            miss = skip_items[0].user_detail if skip_items else "검사에 필요한 정보가 없습니다."
            self.body.addWidget(
                self._hero(
                    "확인에 필요한 정보가 없습니다",
                    miss + "\n\n입력하지 않은 항목은 정상이나 원인 없음으로 보지 않습니다. "
                    "정보를 입력한 뒤 다시 점검해 주세요.",
                )
            )
            recheck_btn = primary_button("정보 확인 후 다시 점검")
            recheck_btn.clicked.connect(self.recheck.emit)
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(recheck_btn, save_btn)

        elif kind == "Q":
            miss = unknown_items[0].user_detail if unknown_items else "일부 항목을 조회하지 못했습니다."
            self.body.addWidget(
                self._hero(
                    "일부 항목을 확인하지 못했습니다",
                    miss + "\n\n조회 실패는 정상이나 원인 없음이 아닙니다. 잠시 후 다시 점검하거나 "
                    "기술지원 자료를 저장해 주세요.",
                )
            )
            recheck_btn = primary_button("다시 점검하기")
            recheck_btn.clicked.connect(self.recheck.emit)
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(recheck_btn, save_btn)

        elif kind == "S":
            if vpn_gate:
                self.body.addWidget(
                    self._hero(
                        "VPN 연결 후 다시 점검해 주세요",
                        case.user_summary,
                    )
                )
                connect_btn = primary_button("VPN 연결 문제 검사하기")
                connect_btn.clicked.connect(self.goto_connect_check.emit)
                recheck_btn = secondary_button("VPN 연결 후 다시 점검")
                recheck_btn.clicked.connect(self.recheck.emit)
                self._add_primary_actions(connect_btn, recheck_btn)
            else:
                self.body.addWidget(
                    self._hero(
                        "일부 검사를 실행하지 못했습니다",
                        case.user_summary
                        + "\n\n아직 검사하지 않은 항목은 입력 누락도, 정상도, 이상 없음도 아닙니다.",
                    )
                )
                recheck_btn = primary_button("다시 점검하기")
                recheck_btn.clicked.connect(self.recheck.emit)
                save_btn = secondary_button("기술지원 자료 저장")
                save_btn.clicked.connect(self.save_report.emit)
                self._add_primary_actions(recheck_btn, save_btn)

        elif kind == "E":
            self.body.addWidget(
                self._hero(
                    "복구 후 점검을 마쳤어요",
                    "명령이 끝난 것과 증상이 해결된 것은 다릅니다. "
                    "아래 선택으로 실제 증상이 사라졌는지 확인해 주세요. "
                    "같은 복구가 상태를 바꾸지 못했다면 반복하지 않고 기술지원 자료를 저장합니다.",
                )
            )
            if rec_pairs:
                only_collect_e = all(spec.id == "collect_logs" for spec, _ in rec_pairs)
                sec = QLabel("권장 자료 수집" if only_collect_e else "아직 시도할 수 있는 다른 방법")
                sec.setObjectName("cardTitle")
                self.body.addWidget(sec)
                for spec, reason in rec_pairs:
                    self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
            save_btn = secondary_button("기술지원 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            self._add_primary_actions(save_btn)

        else:
            # N — checks ran and showed no abnormal observation. Not "cause unknown".
            self.body.addWidget(
                self._hero(
                    "실행한 검사에서는 이상 상태가 없습니다",
                    "이 결과는 증상이 해결되었다는 뜻이 아닙니다. "
                    "VPN에서 다시 연결해 보시고, 문제가 계속되면 기술지원 자료를 저장해 주세요.",
                )
            )
            actions: list[QPushButton] = []
            if report.symptom_id == "disconnect_reconnect":
                mon = primary_button("VPN 연결 상태 추가 점검")
                mon.clicked.connect(self.request_monitor.emit)
                actions.append(mon)
            save_btn = primary_button("진단 자료 저장") if not actions else secondary_button("진단 자료 저장")
            save_btn.clicked.connect(self.save_report.emit)
            actions.append(save_btn)
            if report.symptom_id != "disconnect_reconnect":
                recheck_btn = secondary_button("다시 점검하기")
                recheck_btn.clicked.connect(self.recheck.emit)
                actions.append(recheck_btn)
            self._add_primary_actions(*actions)

        # —— Collapsed technical detail ——
        counts = report.counts()
        detail_toggle = secondary_button("상세 점검 결과 보기")
        detail_toggle.setCheckable(True)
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

        def _dtog(checked: bool) -> None:
            detail_host.setVisible(checked)
            detail_toggle.setText("상세 점검 결과 접기" if checked else "상세 점검 결과 보기")

        detail_toggle.toggled.connect(_dtog)
        self.body.addStretch(1)

        # Console content
        if preserve_console:
            self.append_log(f"===== [복구 후 자동 재진단] {report.symptom_title} =====")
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
            self.append_log("[중지] 사용자 요청으로 남은 진단 항목이 중단되었습니다.")
            self.set_run_state("cancelled")
        elif preserve_console:
            if counts.get("fail", 0) == 0 and counts.get("warn", 0) == 0 and counts.get("unknown", 0) == 0:
                self.append_log("[재진단] PC 이상은 없습니다. 실제 VPN 연결로 확인해 주세요.")
                self.set_run_state("resolved")
            else:
                self.append_log("[추가 확인 필요] 재진단에서 잔여 항목이 있습니다.")
                self.set_run_state("needs_check")
        else:
            self.append_log(f"[완료] {report.headline()}")
            self.set_run_state("idle")

    def append_log(self, text: str) -> None:
        self.console.appendPlainText(text)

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
            "점검 정보가 변경되었습니다. 아래 결과는 이전 조건 기준이므로, "
            "『다시 점검하기』로 새 진단을 실행해 주세요."
        )
        self.stale_banner.show()

    @property
    def symptom_id(self) -> str:
        return self._symptom_id
