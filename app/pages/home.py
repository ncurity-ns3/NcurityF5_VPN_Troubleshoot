"""Home page — glanceable health status + clear entry points."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.widgets import (
    info_row,
    make_card,
    page_header,
    primary_button,
    secondary_button,
)

_ITEM_STATUS_OBJ = {
    "ok": "healthOk",
    "warn": "healthWarn",
    "fail": "healthBad",
    "unknown": "healthPending",
    "info": "healthPending",
}
_ITEM_STATUS_LABEL = {
    "ok": "정상",
    "warn": "주의",
    "fail": "오류",
    "unknown": "확인 불가",
    "info": "참고 정보",
}
_OVERALL = {
    "Healthy": (
        "정상",
        "healthOk",
        "VPN 프로그램의 주요 구성 요소가 정상이에요. VPN 연결 상태는 문제 해결에서 확인할 수 있어요.",
    ),
    "Warning": (
        "주의 필요",
        "healthWarn",
        "확인이 필요한 항목이 있어요. 문제 해결을 시작해 주세요.",
    ),
    "Unhealthy": (
        "문제 있음",
        "healthBad",
        "VPN 프로그램에 필요한 구성 요소가 빠져 있거나 문제가 확인되었어요. 문제 해결을 시작해 주세요.",
    ),
    "Unknown": (
        "확인 불가",
        "healthPending",
        "일부 항목을 확인하지 못했어요. 다시 확인해 주세요.",
    ),
    "NotChecked": ("미확인", "healthPending", "아직 설치 상태를 확인하지 않았어요."),
}


def _short(text: str, limit: int = 90) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class _ExpandableHealthChip(QFrame):
    """Clickable health item chip with collapsed-by-default evidence drawer."""

    def __init__(
        self,
        label: str,
        status: str,
        detail: str = "",
        evidence: list[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("healthChip")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._expanded = False

        lines: list[str] = []
        if detail:
            lines.append(f"요약: {detail}")
        if evidence:
            lines.extend(evidence)
        self._has_details = bool(lines)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)

        self._arrow = QLabel("▸" if self._has_details else "")
        self._arrow.setObjectName("muted")
        self._arrow.setFixedWidth(12)
        head.addWidget(self._arrow)

        name = QLabel(label)
        name.setWordWrap(False)
        badge = QLabel(_ITEM_STATUS_LABEL.get(status, status))
        badge.setObjectName(_ITEM_STATUS_OBJ.get(status, "healthPending"))
        badge.style().unpolish(badge)
        badge.style().polish(badge)
        head.addWidget(name, stretch=1)
        head.addWidget(badge, alignment=Qt.AlignmentFlag.AlignRight)
        root.addLayout(head)

        self._detail_box = QWidget(self)
        dlay = QVBoxLayout(self._detail_box)
        dlay.setContentsMargins(16, 4, 2, 2)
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
            self.setToolTip("클릭하면 자세한 확인 내용을 볼 수 있어요.")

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


class HomePage(QWidget):
    open_user_info = pyqtSignal()
    open_issues = pyqtSignal()
    open_tools = pyqtSignal()
    open_guide = pyqtSignal()
    refresh_health = pyqtSignal()
    start_troubleshoot = pyqtSignal()
    continue_troubleshoot = pyqtSignal()
    restart_troubleshoot = pyqtSignal()
    solve_found_issues = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        root.addWidget(
            page_header(
                "F5 SSL VPN 문제 해결 도구",
                "VPN 상태를 확인하고 연결 문제를 해결할 수 있어요.",
            )
        )

        # —— Install health ——
        health = make_card()
        hl = QVBoxLayout(health)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(10)

        top = QHBoxLayout()
        ht = QLabel("VPN 프로그램 상태")
        ht.setObjectName("cardTitle")
        top.addWidget(ht)
        top.addStretch(1)
        self.health_badge = QLabel("확인 중…")
        self.health_badge.setObjectName("healthPending")
        top.addWidget(self.health_badge)
        hl.addLayout(top)

        self.health_summary = QLabel("설치 상태를 확인하고 있어요…")
        self.health_summary.setObjectName("muted")
        self.health_summary.setWordWrap(True)
        hl.addWidget(self.health_summary)

        counts_row = QHBoxLayout()
        counts_row.setSpacing(8)
        self.count_ok = QLabel("정상 0")
        self.count_ok.setObjectName("healthOk")
        self.count_warn = QLabel("주의 0")
        self.count_warn.setObjectName("healthWarn")
        self.count_fail = QLabel("오류 0")
        self.count_fail.setObjectName("healthBad")
        self.count_unknown = QLabel("확인 불가 0")
        self.count_unknown.setObjectName("healthPending")
        for w in (self.count_ok, self.count_warn, self.count_fail, self.count_unknown):
            counts_row.addWidget(w)
        counts_row.addStretch(1)
        self.refresh_btn = secondary_button("다시 확인")
        self.refresh_btn.clicked.connect(self.refresh_health.emit)
        counts_row.addWidget(self.refresh_btn)
        hl.addLayout(counts_row)

        self.attention_title = QLabel("확인이 필요한 항목")
        self.attention_title.setObjectName("cardTitle")
        self.attention_title.hide()
        hl.addWidget(self.attention_title)

        self.attention_host = QVBoxLayout()
        self.attention_host.setContentsMargins(0, 0, 0, 0)
        self.attention_host.setSpacing(6)
        hl.addLayout(self.attention_host)

        self.btn_solve_found = primary_button("발견된 문제 해결하기")
        self.btn_solve_found.setMinimumHeight(40)
        self.btn_solve_found.clicked.connect(self.solve_found_issues.emit)
        self.btn_solve_found.hide()
        hl.addWidget(self.btn_solve_found)
        self.attention_items: list[tuple[str, str, str]] = []

        self.ok_toggle = secondary_button("상세 정보 보기")
        self.ok_toggle.setCheckable(True)
        self.ok_toggle.setChecked(False)
        self.ok_toggle.hide()
        hl.addWidget(self.ok_toggle)

        self.ok_host = QWidget()
        self.ok_host.hide()
        ok_lay = QVBoxLayout(self.ok_host)
        ok_lay.setContentsMargins(0, 0, 0, 0)
        ok_lay.setSpacing(6)
        self.items_grid = QGridLayout()
        self.items_grid.setContentsMargins(0, 0, 0, 0)
        self.items_grid.setHorizontalSpacing(10)
        self.items_grid.setVerticalSpacing(8)
        ok_lay.addLayout(self.items_grid)
        hl.addWidget(self.ok_host)

        def _toggle_ok(checked: bool) -> None:
            self.ok_host.setVisible(checked)
            self.ok_toggle.setText("상세 정보 접기" if checked else "상세 정보 보기")

        self.ok_toggle.toggled.connect(_toggle_ok)

        root.addWidget(health)

        # —— Primary next step ——
        hero = make_card()
        hero.setObjectName("heroCard")
        hero_l = QVBoxLayout(hero)
        hero_l.setContentsMargins(20, 18, 20, 18)
        hero_l.setSpacing(12)

        self.hero_title = QLabel("VPN 사용에 문제가 있나요?")
        self.hero_title.setObjectName("cardTitle")
        hero_l.addWidget(self.hero_title)

        self.hero_desc = QLabel(
            "VPN 연결이 되지 않거나 사용 중 문제가 발생하면 아래 버튼을 눌러주세요."
        )
        self.hero_desc.setObjectName("muted")
        self.hero_desc.setWordWrap(True)
        hero_l.addWidget(self.hero_desc)

        self.session_status = QLabel("")
        self.session_status.setObjectName("muted")
        self.session_status.setWordWrap(True)
        self.session_status.hide()
        hero_l.addWidget(self.session_status)

        self.btn_start = primary_button("문제 해결 시작")
        self.btn_start.setMinimumHeight(40)
        self.btn_start.clicked.connect(self.start_troubleshoot.emit)
        hero_l.addWidget(self.btn_start)

        self.resume_row = QWidget()
        resume_l = QHBoxLayout(self.resume_row)
        resume_l.setContentsMargins(0, 0, 0, 0)
        resume_l.setSpacing(10)
        self.btn_continue = primary_button("이어서 진행하기")
        self.btn_continue.setMinimumHeight(40)
        self.btn_continue.clicked.connect(self.continue_troubleshoot.emit)
        self.btn_restart = secondary_button("새로 시작")
        self.btn_restart.setMinimumHeight(40)
        self.btn_restart.clicked.connect(self.restart_troubleshoot.emit)
        resume_l.addWidget(self.btn_continue, stretch=3)
        resume_l.addWidget(self.btn_restart, stretch=1)
        self.resume_row.hide()
        hero_l.addWidget(self.resume_row)

        root.addWidget(hero)
        root.addStretch(1)

    def _polish(self, label: QLabel) -> None:
        label.style().unpolish(label)
        label.style().polish(label)

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _make_item_chip(
        self,
        label: str,
        status: str,
        detail: str = "",
        evidence: list[str] | None = None,
    ) -> _ExpandableHealthChip:
        return _ExpandableHealthChip(label, status, detail, evidence)

    def overall_status_text(self) -> str:
        return self.health_badge.text()

    def _make_attention_row(self, label: str, status: str, detail: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("healthAttention")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        name = QLabel(label)
        name.setObjectName("cardTitle")
        badge = QLabel(_ITEM_STATUS_LABEL.get(status, status))
        badge.setObjectName(_ITEM_STATUS_OBJ.get(status, "healthPending"))
        self._polish(badge)
        head.addWidget(name, stretch=1)
        head.addWidget(badge)
        lay.addLayout(head)
        if detail:
            det = QLabel(_short(detail, 120))
            det.setObjectName("muted")
            det.setWordWrap(True)
            lay.addWidget(det)
        return frame

    def set_solve_session_state(self, active: bool, summary: str = "") -> None:
        """Toggle home CTA between first start and resume/restart."""
        if active:
            self.hero_title.setText("진행 중인 VPN 문제 해결이 있어요.")
            self.hero_desc.setText("이어서 진행하거나 처음부터 새로 시작할 수 있어요.")
            self.session_status.setText(summary or "진행 중인 점검이 있어요.")
            self.session_status.show()
            self.btn_start.hide()
            self.resume_row.show()
        else:
            self.hero_title.setText("VPN 사용에 문제가 있나요?")
            self.hero_desc.setText(
                "VPN 연결이 되지 않거나 사용 중 문제가 발생하면 아래 버튼을 눌러주세요."
            )
            self.session_status.hide()
            self.session_status.setText("")
            self.resume_row.hide()
            self.btn_start.show()
            self.btn_start.setText("문제 해결 시작")

    def set_user_info_status(self, complete: bool, summary: str = "") -> None:
        # Kept for compatibility; solve CTA is driven by set_solve_session_state.
        return

    def set_health_idle(self) -> None:
        self._apply_overall("NotChecked", "설치 상태 확인을 준비하고 있어요…")
        self._set_counts(0, 0, 0, 0)
        self._clear_layout(self.attention_host)
        self.attention_title.hide()
        self.btn_solve_found.hide()
        self.attention_items = []
        self._clear_layout(self.items_grid)
        self.ok_toggle.hide()
        self.ok_toggle.setChecked(False)
        self.ok_host.hide()
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("다시 확인")

    def set_health_pending(self) -> None:
        self.health_badge.setText("확인 중…")
        self.health_badge.setObjectName("healthPending")
        self._polish(self.health_badge)
        self.health_summary.setText("설치 상태를 확인하고 있어요…")
        self._set_counts(0, 0, 0, 0)
        self._clear_layout(self.attention_host)
        self.attention_title.hide()
        self.btn_solve_found.hide()
        self.attention_items = []
        self._clear_layout(self.items_grid)
        self.ok_toggle.hide()
        self.ok_toggle.setChecked(False)
        self.ok_host.hide()
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("확인 중…")

    def _apply_overall(self, status: str, summary_override: str | None = None) -> None:
        text, obj, default_summary = _OVERALL.get(
            status, _OVERALL["NotChecked"]
        )
        self.health_badge.setText(text)
        self.health_badge.setObjectName(obj)
        self._polish(self.health_badge)
        self.health_summary.setText(summary_override or default_summary)

    def _set_counts(self, ok: int, warn: int, fail: int, unknown: int) -> None:
        self.count_ok.setText(f"정상 {ok}")
        self.count_warn.setText(f"주의 {warn}")
        self.count_fail.setText(f"오류 {fail}")
        self.count_unknown.setText(f"확인 불가 {unknown}")
        for w in (self.count_ok, self.count_warn, self.count_fail, self.count_unknown):
            self._polish(w)

    def set_health(
        self,
        status: str,
        summary: str,
        reasons: list[str],
        items: list | None = None,
    ) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("다시 확인")
        status = status or summary or "NotChecked"
        if status in _OVERALL:
            self._apply_overall(status)
        else:
            self._apply_overall("NotChecked")

        self._clear_layout(self.attention_host)
        self._clear_layout(self.items_grid)
        self.attention_items = []

        counts = {"ok": 0, "warn": 0, "fail": 0, "unknown": 0}
        attention: list = []
        ok_items: list = []

        if items:
            for it in items:
                st = getattr(it, "status", "unknown")
                if st in counts:
                    counts[st] += 1
                label = getattr(it, "label", "") or "항목"
                label = {
                    "Edge Client 설치": "VPN 프로그램 설치",
                    "F5 구성 요소 검사": "VPN 프로그램 구성 요소",
                    "필수 구성 요소": "VPN 프로그램에 필요한 구성 요소",
                    "F5 서비스 동작": "VPN 프로그램 서비스",
                    "OS VPN 서비스": "Windows VPN 서비스",
                    "VPN 어댑터": "F5 VPN 어댑터",
                    "Windows VPN 연결 장치": "Windows VPN 연결 장치",
                }.get(label, label)
                detail = (getattr(it, "detail", "") or "").strip()
                evidence = list(getattr(it, "evidence", []) or [])
                if st in ("warn", "fail", "unknown"):
                    attention.append((label, st, detail))
                    self.attention_items.append((getattr(it, "label", "") or label, st, detail))
                elif st == "ok":
                    ok_items.append((label, st, detail, evidence))

        self._set_counts(
            counts["ok"],
            counts["warn"],
            counts["fail"],
            counts["unknown"],
        )

        if attention:
            self.attention_title.show()
            for label, st, detail in attention:
                self.attention_host.addWidget(self._make_attention_row(label, st, detail))
            self.btn_solve_found.show()
        else:
            self.attention_title.hide()
            self.btn_solve_found.hide()

        # 정상 항목은 접힌 영역에서만 확인
        self.ok_toggle.setChecked(False)
        self.ok_host.hide()
        if ok_items:
            self.ok_toggle.show()
            self.ok_toggle.setText("상세 정보 보기")
            for idx, (label, st, detail, evidence) in enumerate(ok_items):
                chip = self._make_item_chip(label, st, detail, evidence)
                self.items_grid.addWidget(
                    chip, idx // 2, idx % 2, alignment=Qt.AlignmentFlag.AlignTop
                )
        else:
            self.ok_toggle.hide()

        # Fallback if no item list: show reasons briefly
        if not attention and not ok_items and reasons:
            for r in reasons[:3]:
                if not r or "정상으로 보입니다" in r:
                    continue
                self.attention_title.show()
                self.attention_host.addWidget(
                    self._make_attention_row("참고", "warn", r)
                )
                self.attention_items.append(("참고", "warn", r))
                self.btn_solve_found.show()
