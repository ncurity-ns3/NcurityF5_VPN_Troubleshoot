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
    "suspect": ("주의", "healthWarn"),
    "pc_issue": ("오류", "healthBad"),
    "unknown": ("확인 불가", "healthPending"),
    "needs_admin": ("관리자 확인", "healthPending"),
    "info": ("참고", "healthPending"),
    "skip": ("미실행", "healthPending"),
}

_RUN_STATE_UI = {
    "idle": ("대기 중", "healthPending"),
    "running": ("작업 진행 중…", "healthPending"),
    "command_done": ("명령 완료", "healthOk"),
    "resolved": ("명령 완료 · 재진단 정상", "healthOk"),
    "success": ("명령 완료", "healthOk"),
    "partial": ("부분 완료", "healthWarn"),
    "partial_reboot": ("부분 실패 · 재부팅 필요", "healthBad"),
    "mandatory_failed": ("마무리 복구 실패", "healthBad"),
    "failed": ("실패", "healthBad"),
    "cancelled": ("중지됨", "healthWarn"),
    "reboot_needed": ("재부팅 필요", "healthWarn"),
    "recheck_failed": ("재검사 실패", "healthWarn"),
    "needs_check": ("명령 완료 · 추가 확인 필요", "healthWarn"),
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
        root.setContentsMargins(28, 40, 28, 28)
        root.setSpacing(16)
        root.addWidget(page_header("진행 중", "잠시만 기다려 주세요."))
        self.status = QLabel("준비하고 있습니다…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        root.addWidget(self.bar)
        root.addStretch(1)
        stop = secondary_button("중지")
        stop.clicked.connect(self.cancel.emit)
        root.addWidget(stop)

    def set_status(self, text: str) -> None:
        self.status.setText(text)


class UserResultPage(QWidget):
    back_home = pyqtSignal()
    recheck = pyqtSignal()
    save_report = pyqtSignal()
    apply_fix = pyqtSignal(str)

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
        self.btn_back = secondary_button("← 이슈 선택으로 돌아가기")
        self.btn_back.clicked.connect(self.back_home.emit)
        top_row.addWidget(self.btn_back, alignment=Qt.AlignmentFlag.AlignLeft)
        top_row.addStretch(1)
        outer.addLayout(top_row)

        # 2. Selected symptom title
        self.header = page_header("자동 진단 결과", "자동 진단 결과")
        outer.addWidget(self.header)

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
        self.btn_recheck = secondary_button("다시 진단")
        self.btn_recheck.clicked.connect(self.recheck.emit)
        self.btn_save = secondary_button("결과 및 로그 저장")
        self.btn_save.clicked.connect(self.save_report.emit)
        btn_row.addWidget(self.btn_recheck, stretch=1)
        btn_row.addWidget(self.btn_save, stretch=1)
        outer.addLayout(btn_row)

        # 9. Work console + run state
        console_head = QHBoxLayout()
        console_title = QLabel("작업 콘솔")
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
        lay.setSpacing(10)
        defs = [
            ("정상", counts.get("ok", 0), "#1A7F37"),
            ("주의", counts.get("warn", 0), "#B45309"),
            ("오류", counts.get("fail", 0), "#B42318"),
            ("확인 불가", counts.get("unknown", 0), "#475569"),
        ]
        for label, num, color in defs:
            card = make_card()
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(2)
            t = QLabel(label)
            t.setObjectName("muted")
            t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v = QLabel(str(num))
            v.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {color};")
            v.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(t)
            cl.addWidget(v)
            lay.addWidget(card, stretch=1)
        return strip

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
            r_lbl = QLabel(f"권장 이유: {reason}")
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

        btn = primary_button("조치 실행") if primary else secondary_button("실행")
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
    ) -> None:
        self._symptom_id = report.symptom_id
        self._clear_body()

        self.header.title_label.setText(report.symptom_title)  # type: ignore[attr-defined]
        self.header.subtitle_label.setText(f"자동 진단 결과 — {report.headline()}")  # type: ignore[attr-defined]
        self.header.subtitle_label.setVisible(True)  # type: ignore[attr-defined]

        # 3. 4-column summary counts (executed checks only; excludes info/skip)
        self.body.addWidget(self._make_summary_strip(report.counts()))

        # 4. Detailed diagnosis results (expandable, collapsed by default)
        executed = [r for r in report.results if r.status in ("ok", "suspect", "pc_issue", "unknown", "needs_admin")]
        guidance = [r for r in report.results if r.status == "info"]

        sec_diag = QLabel("세부 진단 결과")
        sec_diag.setObjectName("cardTitle")
        self.body.addWidget(sec_diag)
        for r in executed:
            self.body.addWidget(_ExpandableDiagRow(r))

        # 5. Confirmed issues & evidence
        sec_prob = QLabel("확인된 문제 및 판정 근거")
        sec_prob.setObjectName("cardTitle")
        self.body.addWidget(sec_prob)

        prob_card = make_card()
        pl = QVBoxLayout(prob_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(6)
        issues = [r for r in executed if r.status in ("pc_issue", "suspect", "unknown", "needs_admin")]
        if issues:
            for r in issues:
                st_lbl, _ = _STATUS_UI.get(r.status, (r.status, "healthPending"))
                line = QLabel(f"[{st_lbl}] {r.user_label}: {r.user_detail}")
                if r.status == "pc_issue":
                    line.setStyleSheet("color: #B42318; font-weight: 600;")
                line.setWordWrap(True)
                pl.addWidget(line)
        else:
            ok_lbl = QLabel(
                "자동 진단 범위에서는 PC 측 이상이 확인되지 않았습니다. "
                "실제 VPN 증상이 계속된다면 아래 추가 복구 방법 또는 결과·로그 저장을 이용해 주세요."
            )
            ok_lbl.setObjectName("muted")
            ok_lbl.setWordWrap(True)
            pl.addWidget(ok_lbl)

        if guidance:
            for g in guidance:
                g_lbl = QLabel(f"[참고] {g.user_detail}")
                g_lbl.setObjectName("muted")
                g_lbl.setWordWrap(True)
                pl.addWidget(g_lbl)
        self.body.addWidget(prob_card)

        # Build recommended vs additional recovery actions
        sym = get_symptom(report.symptom_id)
        rec_pairs = compute_recommended_actions(report)
        rec_ids = {spec.id for spec, _ in rec_pairs}

        # 6. Recommended actions (confirmed causes only)
        if rec_pairs:
            sec_rec = QLabel("권장 조치 (확인된 원인 기준)")
            sec_rec.setObjectName("cardTitle")
            self.body.addWidget(sec_rec)
            for spec, reason in rec_pairs:
                self.body.addWidget(self._make_action_card(spec, reason=reason, primary=True))

        # 7. Additional recovery actions (optional, deduplicated from recommended)
        add_specs: list[RecoveryActionSpec] = []
        if sym:
            for aid in sym.additional_actions:
                spec = RECOVERY_ACTIONS.get(aid)
                if spec and aid not in rec_ids:
                    add_specs.append(spec)

        if add_specs:
            sec_add = QLabel("추가 복구 방법 (선택적 조치)")
            sec_add.setObjectName("cardTitle")
            self.body.addWidget(sec_add)
            for spec in add_specs:
                self.body.addWidget(self._make_action_card(spec, primary=False))

        self.body.addStretch(1)

        # Populate or append console summary (preserve prior recovery logs during post-fix auto-recheck)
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
                "needs_admin": "ADMIN",
            }.get(r.status, r.status.upper())
            self.append_log(f"[{tag}] {r.user_label}: {r.user_detail}")

        if getattr(report, "cancelled", False):
            self.append_log("[중지] 사용자 요청으로 남은 진단 항목이 중단되었습니다.")
            self.set_run_state("cancelled")
        elif preserve_console:
            counts = report.counts()
            if counts.get("fail", 0) == 0 and counts.get("warn", 0) == 0 and counts.get("unknown", 0) == 0:
                self.append_log(
                    "[재진단 정상] 복구 명령 완료 및 재진단상 확인된 PC 이상 없음 "
                    "(실제 VPN 연결 테스트로 최종 해결 여부를 확인해 주세요)."
                )
                self.set_run_state("resolved")
            else:
                self.append_log(
                    "[추가 확인 필요] 복구 명령은 완료되었으나 재진단에서 잔여 이상 또는 확인 필요 항목이 발견되었습니다."
                )
                self.set_run_state("needs_check")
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
        if busy:
            self.set_run_state("running")

    @property
    def symptom_id(self) -> str:
        return self._symptom_id
