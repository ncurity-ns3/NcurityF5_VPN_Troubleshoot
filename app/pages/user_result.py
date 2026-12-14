"""End-user diagnosis result — summary, expandable findings, recommended/additional fixes, live console."""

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
from app.user_symptoms import RECOVERY_ACTIONS, RecoveryActionSpec, get_symptom
from app.widgets import (
    info_row,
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
) -> list[tuple[RecoveryActionSpec, str]]:
    """Select recommended recovery actions strictly by confirmed diagnosis status.

    - ``pc_issue``: eligible for mapped recovery actions (confirmed PC-side defect).
    - ``suspect``: eligible ONLY for non-destructive actions (never destructive fixes).
    - ``unknown`` / ``needs_admin`` / ``info`` / ``ok`` / ``skip``: NEVER recommended.
    """
    sym = get_symptom(report.symptom_id)
    rec_pairs: list[tuple[RecoveryActionSpec, str]] = []
    rec_ids: set[str] = set()

    for r in report.results:
        if r.status not in ("pc_issue", "suspect"):
            continue
        cand_ids: list[str] = []
        if sym and r.id in sym.recommended_map:
            cand_ids.extend(sym.recommended_map[r.id])
        elif r.fix_action:
            cand_ids.append(r.fix_action)
        for aid in cand_ids:
            spec = RECOVERY_ACTIONS.get(aid)
            if not spec or aid in rec_ids:
                continue
            # Never recommend destructive recovery unless PC issue is actually confirmed
            if r.status != "pc_issue" and spec.destructive:
                continue
            rec_ids.add(aid)
            prefix = "확인된 오류" if r.status == "pc_issue" else "주의(비파괴적 조치)"
            rec_pairs.append((spec, f"[{prefix}] {r.user_label} — {r.user_detail}"))

    return rec_pairs


class _ExpandableDiagRow(QFrame):
    """Clickable diagnosis item row (collapsed by default; expands evidence without extra checks)."""

    def __init__(self, result: CheckResult, parent: QWidget | None = None) -> None:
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
        if result.fix_hint and result.status != "ok":
            lines.append(f"안내: {result.fix_hint}")
        self._has_details = bool(lines)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)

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
            self.setToolTip("클릭하여 상세 판정 근거를 확인하세요.")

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
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 28, 28, 28)
        root.setSpacing(12)
        self.header = page_header("점검 진행 중", "선택한 증상을 확인하고 있습니다.")
        root.addWidget(self.header)

        self.symptom_lbl = QLabel("")
        self.symptom_lbl.setObjectName("cardTitle")
        self.symptom_lbl.setWordWrap(True)
        root.addWidget(self.symptom_lbl)

        self.status = QLabel("준비하고 있습니다…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        root.addWidget(self.bar)

        self.detail_toggle = secondary_button("상세 실행 로그 보기")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.setChecked(False)
        root.addWidget(self.detail_toggle)

        self.detail_log = QPlainTextEdit()
        self.detail_log.setObjectName("logView")
        self.detail_log.setReadOnly(True)
        self.detail_log.setMinimumHeight(140)
        self.detail_log.hide()
        root.addWidget(self.detail_log, stretch=1)

        def _toggle_detail(checked: bool) -> None:
            self.detail_log.setVisible(checked)
            self.detail_toggle.setText("상세 실행 로그 접기" if checked else "상세 실행 로그 보기")

        self.detail_toggle.toggled.connect(_toggle_detail)
        root.addStretch(1)
        stop = secondary_button("중지")
        stop.clicked.connect(self.cancel.emit)
        root.addWidget(stop)

    def reset_for_run(self, symptom_title: str = "", *, indeterminate: bool = True) -> None:
        self.header.title_label.setText("점검 진행 중")  # type: ignore[attr-defined]
        self.header.subtitle_label.setText("선택한 증상을 확인하고 있습니다.")  # type: ignore[attr-defined]
        self.symptom_lbl.setText(f"선택 증상: {symptom_title}" if symptom_title else "")
        self.status.setText("준비하고 있습니다…")
        self.detail_log.clear()
        self.detail_toggle.setChecked(False)
        self.detail_log.hide()
        if indeterminate:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(0)

    def set_status(self, text: str) -> None:
        self.status.setText(text)
        if text:
            self.detail_log.appendPlainText(text)

    def set_progress(self, current: int, total: int, label: str = "") -> None:
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(min(current, total))
            msg = f"점검 중 ({current}/{total})"
            if label:
                msg = f"{msg}: {label}"
            self.status.setText(msg)
            self.detail_log.appendPlainText(msg)
        else:
            self.bar.setRange(0, 0)
            if label:
                self.set_status(label)


class UserResultPage(QWidget):
    back_home = pyqtSignal()
    recheck = pyqtSignal()
    save_report = pyqtSignal()
    apply_fix = pyqtSignal(str)
    outcome_resolved = pyqtSignal()
    outcome_unresolved = pyqtSignal()
    outcome_recheck = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._symptom_id = ""
        self._busy = False
        self._action_buttons: list[QPushButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(8)

        # 1. Back button
        top_row = QHBoxLayout()
        self.btn_back = secondary_button("← 증상 선택으로 돌아가기")
        self.btn_back.clicked.connect(self.back_home.emit)
        top_row.addWidget(self.btn_back, alignment=Qt.AlignmentFlag.AlignLeft)
        top_row.addStretch(1)
        outer.addLayout(top_row)

        # 2. Selected symptom title
        self.header = page_header("진단 결과", "진단 결과")
        outer.addWidget(self.header)

        # Post-recovery outcome (hidden until recheck after fix)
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
            "VPN 프로그램에서 연결·업무 통신을 다시 확인한 뒤 아래를 선택해 주세요."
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
        self.body.setSpacing(8)
        self.body.setContentsMargins(0, 0, 8, 0)
        w_lay.addWidget(host, stretch=1)
        scroll.setWidget(wrapper)
        outer.addWidget(scroll, stretch=3)

        # 8. Recheck + Save report/logs row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_recheck = secondary_button("다시 점검하기")
        self.btn_recheck.clicked.connect(self.recheck.emit)
        self.btn_save = secondary_button("기술지원 자료 저장")
        self.btn_save.clicked.connect(self.save_report.emit)
        btn_row.addWidget(self.btn_recheck, stretch=1)
        btn_row.addWidget(self.btn_save, stretch=1)
        outer.addLayout(btn_row)

        # 9. Work console + run state
        console_head = QHBoxLayout()
        console_title = QLabel("상세 실행 로그")
        console_title.setObjectName("cardTitle")
        self.run_state_badge = QLabel("대기 중")
        self.run_state_badge.setObjectName("healthPending")
        console_head.addWidget(console_title)
        console_head.addStretch(1)
        console_head.addWidget(self.run_state_badge)
        outer.addLayout(console_head)

        self.console = QPlainTextEdit()
        self.console.setObjectName("logView")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(130)
        self.console.setMaximumHeight(200)
        outer.addWidget(self.console, stretch=1)

    def _clear_body(self) -> None:
        self._action_buttons.clear()
        while self.body.count():
            item = self.body.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

    def _make_summary_strip(self, counts: dict[str, int]) -> QWidget:
        strip = QWidget()
        lay = QHBoxLayout(strip)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        defs = [
            ("정상", counts.get("ok", 0), "#1A7F37"),
            ("오류", counts.get("fail", 0), "#B42318"),
            ("추가 확인", counts.get("warn", 0), "#B45309"),
            ("확인 불가", counts.get("unknown", 0), "#475569"),
            ("미검사", counts.get("skip", 0), "#64748B"),
            ("담당자", counts.get("needs_admin", 0), "#0260EA"),
        ]
        for label, num, color in defs:
            card = make_card()
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(2)
            t = QLabel(label)
            t.setObjectName("muted")
            t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v = QLabel(str(num))
            v.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {color};")
            v.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(t)
            cl.addWidget(v)
            lay.addWidget(card, stretch=1)
        return strip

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
            r_lbl = QLabel(f"이 작업이 필요한 이유: {reason}")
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
        impact_bits: list[str] = []
        if spec.destructive or spec.requires_confirm:
            impact_bits.append("시스템 설정에 영향을 줄 수 있음")
        if any(aid in ("reinstall_edge_client", "launch_installer", "netsh_reset", "run_sfc", "run_dism_restore", "repair_wan_miniport", "install_root_certs", "restart_f5_services", "restart_vpn_services") for aid in spec.steps) or spec.requires_confirm:
            from app.actions import HIGH_RISK_ACTIONS

            if any(s in HIGH_RISK_ACTIONS for s in spec.steps):
                impact_bits.append("관리자 권한 필요")
        if spec.needs_reboot:
            impact_bits.append("재부팅 필요")
        if impact_bits:
            imp = QLabel("영향: " + " · ".join(impact_bits))
            imp.setStyleSheet("color: #475569; font-size: 12px;")
            imp.setWordWrap(True)
            left.addWidget(imp)
        row.addLayout(left, stretch=1)

        btn = primary_button("복구 시작") if primary else secondary_button("실행")
        btn.setMinimumWidth(92)
        btn.setEnabled(not self._busy)
        btn.clicked.connect(lambda _=False, aid=spec.id: self.apply_fix.emit(aid))
        self._action_buttons.append(btn)
        row.addWidget(btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        return card

    def show_report(
        self,
        report: DiagnosisReport,
        *,
        preserve_console: bool = False,
        show_outcome: bool = False,
        reboot_needed: bool = False,
    ) -> None:
        self._symptom_id = report.symptom_id
        self._clear_body()

        # Outcome only after recovery/recheck — never on first diagnosis view
        if show_outcome or preserve_console:
            self.show_post_recovery_outcome(reboot_needed=reboot_needed)
            self.outcome_title.setText(
                "복구 작업 후 재점검이 끝났습니다"
                if preserve_console
                else "VPN 연결을 다시 확인한 뒤 선택해 주세요"
            )
        else:
            self.hide_post_recovery_outcome()

        self.header.title_label.setText(report.symptom_title)  # type: ignore[attr-defined]
        self.header.subtitle_label.setText(report.headline())  # type: ignore[attr-defined]
        self.header.subtitle_label.setVisible(True)  # type: ignore[attr-defined]

        counts = report.counts()
        strip_counts = {
            "ok": counts.get("ok", 0),
            "fail": counts.get("fail", 0),
            "warn": counts.get("warn", 0),
            "unknown": counts.get("unknown", 0),
            "skip": counts.get("skip", 0),
            "needs_admin": counts.get("needs_admin", 0),
        }
        self.body.addWidget(self._make_summary_strip(strip_counts))

        ok_items = [r for r in report.results if r.status == "ok"]
        issue_items = [r for r in report.results if r.status == "pc_issue"]
        warn_items = [r for r in report.results if r.status == "suspect"]
        admin_items = [r for r in report.results if r.status == "needs_admin"]
        unknown_items = [r for r in report.results if r.status == "unknown"]
        skip_items = [r for r in report.results if r.status == "skip"]
        guidance = [r for r in report.results if r.status == "info"]
        executed = [
            r
            for r in report.results
            if r.status in ("ok", "suspect", "pc_issue", "unknown", "needs_admin", "skip", "info")
        ]

        # 1) Confirmed problems / not confirmed (no duplicate dump of every row here)
        sec_prob = QLabel("확인된 문제 및 확인하지 못한 사항")
        sec_prob.setObjectName("cardTitle")
        self.body.addWidget(sec_prob)

        prob_card = make_card()
        pl = QVBoxLayout(prob_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(6)

        confirmed = issue_items + warn_items
        if confirmed:
            for r in confirmed:
                st_lbl, _ = _STATUS_UI.get(r.status, (r.status, "healthPending"))
                line = QLabel(f"[{st_lbl}] {r.user_label}: {r.user_detail}")
                if r.status == "pc_issue":
                    line.setStyleSheet("color: #B42318; font-weight: 600;")
                line.setWordWrap(True)
                pl.addWidget(line)
        else:
            msg = report.headline()
            if skip_items or unknown_items or admin_items:
                msg += " 아래 미검사·확인 불가·담당자 확인 항목을 함께 확인해 주세요."
            else:
                msg += " 검사 결과가 정상이어도 실제 VPN 사용에 문제가 있을 수 있습니다."
            ok_lbl = QLabel(msg)
            ok_lbl.setObjectName("muted")
            ok_lbl.setWordWrap(True)
            pl.addWidget(ok_lbl)

        for r in admin_items:
            line = QLabel(f"[담당자 확인] {r.user_label}: {r.user_detail}")
            line.setStyleSheet("color: #0260EA;")
            line.setWordWrap(True)
            pl.addWidget(line)
        for r in unknown_items:
            line = QLabel(f"[확인 불가] {r.user_label}: {r.user_detail}")
            line.setObjectName("muted")
            line.setWordWrap(True)
            pl.addWidget(line)
        for r in skip_items:
            line = QLabel(f"[미검사] {r.user_label}: {r.user_detail}")
            line.setObjectName("muted")
            line.setWordWrap(True)
            pl.addWidget(line)
        for g in guidance:
            g_lbl = QLabel(f"[참고] {g.user_detail}")
            g_lbl.setObjectName("muted")
            g_lbl.setWordWrap(True)
            pl.addWidget(g_lbl)
        self.body.addWidget(prob_card)

        # 2) Recommended fixes / contact guidance
        sym = get_symptom(report.symptom_id)
        rec_pairs = compute_recommended_actions(report)
        # Filter out reinstall when only optional/info findings
        rec_pairs = [
            (spec, reason)
            for spec, reason in rec_pairs
            if not (
                spec.id == "reinstall_edge_client"
                and not any(r.status == "pc_issue" for r in report.results)
            )
        ]
        rec_ids = {spec.id for spec, _ in rec_pairs}

        if rec_pairs:
            sec_rec = QLabel("권장 해결 방법")
            sec_rec.setObjectName("cardTitle")
            self.body.addWidget(sec_rec)
            for spec, reason in rec_pairs:
                self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))
        elif admin_items and not issue_items:
            sec_rec = QLabel("다음 안내")
            sec_rec.setObjectName("cardTitle")
            self.body.addWidget(sec_rec)
            tip = make_card()
            tl = QVBoxLayout(tip)
            tl.setContentsMargins(14, 12, 14, 12)
            tip_lbl = QLabel(
                "PC에서 확정할 수 없는 항목이 있습니다. "
                "기술지원 자료를 저장한 뒤 고객사 VPN 담당자에게 문의해 주세요."
            )
            tip_lbl.setWordWrap(True)
            tl.addWidget(tip_lbl)
            self.body.addWidget(tip)

        add_specs: list[RecoveryActionSpec] = []
        if sym:
            for aid in sym.additional_actions:
                spec = RECOVERY_ACTIONS.get(aid)
                if not spec or aid in rec_ids:
                    continue
                # Do not offer destructive reinstall as "other" when no pc_issue
                if spec.destructive and not issue_items and aid == "reinstall_edge_client":
                    continue
                add_specs.append(spec)

        if add_specs:
            sec_add = QLabel("다른 해결 방법")
            sec_add.setObjectName("cardTitle")
            self.body.addWidget(sec_add)
            for spec in add_specs:
                self.body.addWidget(self._make_action_card(spec, primary=False))

        # 3) Detailed results (collapsed groups) — avoid duplicating the summary list
        def _add_section(title: str, rows: list[CheckResult], *, collapsed: bool = False) -> None:
            if not rows:
                return
            sec = QLabel(title)
            sec.setObjectName("cardTitle")
            self.body.addWidget(sec)
            if collapsed:
                toggle = secondary_button(f"{title} 펼치기 ({len(rows)})")
                toggle.setCheckable(True)
                host = QWidget()
                host.hide()
                hl = QVBoxLayout(host)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(6)
                for r in rows:
                    hl.addWidget(_ExpandableDiagRow(r))
                self.body.addWidget(toggle)
                self.body.addWidget(host)

                def _tog(checked: bool, b=host, tb=toggle, t=title, n=len(rows)) -> None:
                    b.setVisible(checked)
                    tb.setText(f"{t} 접기" if checked else f"{t} 펼치기 ({n})")

                toggle.toggled.connect(_tog)
            else:
                for r in rows:
                    self.body.addWidget(_ExpandableDiagRow(r))

        _add_section("상세 진단 결과 — 오류", issue_items)
        _add_section("상세 진단 결과 — 추가 확인", warn_items)
        _add_section("상세 진단 결과 — 정상", ok_items, collapsed=True)
        _add_section("상세 진단 결과 — 미검사/참고", skip_items + guidance, collapsed=True)

        self.body.addStretch(1)

        if preserve_console:
            self.append_log(f"===== [복구 후 자동 재진단] {report.symptom_title} =====")
        else:
            self.console.clear()
            self.append_log(f"[진단 시작] {report.symptom_title}")

        for r in executed:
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
            if (
                counts.get("fail", 0) == 0
                and counts.get("warn", 0) == 0
                and counts.get("unknown", 0) == 0
            ):
                self.append_log(
                    "[재진단] 복구 후 점검에서 PC 이상은 없습니다. "
                    "실제 VPN 연결로 해결 여부를 확인해 주세요."
                )
                self.set_run_state("resolved")
            else:
                self.append_log(
                    "[추가 확인 필요] 복구 후 점검에서 잔여 이상 또는 확인 필요 항목이 있습니다."
                )
                self.set_run_state("needs_check")
            self.show_post_recovery_outcome(reboot_needed=reboot_needed)
        else:
            self.append_log(f"[완료] 진단 완료 — {report.headline()}")
            self.set_run_state("idle")

    def append_log(self, text: str) -> None:
        self.console.appendPlainText(text)

    def set_run_state(self, state: str) -> None:
        text, obj = _RUN_STATE_UI.get(state, _RUN_STATE_UI["idle"])
        self.run_state_badge.setText(text)
        self.run_state_badge.setObjectName(obj)
        self.run_state_badge.style().unpolish(self.run_state_badge)
        self.run_state_badge.style().polish(self.run_state_badge)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in self._action_buttons:
            btn.setEnabled(not busy)
        self.btn_recheck.setEnabled(not busy)
        self.btn_save.setEnabled(not busy)
        self.btn_back.setEnabled(not busy)
        for btn in (self.btn_resolved, self.btn_unresolved, self.btn_outcome_recheck):
            btn.setEnabled(not busy)
        if busy:
            self.set_run_state("running")

    @property
    def symptom_id(self) -> str:
        return self._symptom_id
