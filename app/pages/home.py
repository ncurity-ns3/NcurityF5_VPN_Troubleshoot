"""Home page — glanceable health status + clear entry points."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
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
    "skip": "healthPending",
}
_ITEM_STATUS_LABEL = {
    "ok": "정상",
    "warn": "주의",
    "fail": "오류",
    "skip": "미검사",
}
_OVERALL = {
    "Healthy": ("정상", "healthOk", "Edge Client 설치·구성이 정상으로 보입니다."),
    "Warning": ("주의 필요", "healthWarn", "대부분은 정상이나, 아래 주의 항목을 확인해 주세요."),
    "Unhealthy": ("문제 있음", "healthBad", "설치 상태에 문제가 있습니다. 아래 오류 항목을 확인해 주세요."),
    "NotChecked": ("미확인", "healthPending", "아직 설치 상태를 확인하지 않았습니다."),
}


def _short(text: str, limit: int = 90) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class HomePage(QWidget):
    open_user_info = pyqtSignal()
    open_issues = pyqtSignal()
    open_tools = pyqtSignal()
    open_guide = pyqtSignal()
    refresh_health = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        root.addWidget(
            page_header(
                "F5 SSL VPN 트러블슈팅",
                "설치 상태를 자동으로 확인합니다. 조치 전에 사용자 정보를 입력해 주세요.",
            )
        )

        # —— Install health ——
        health = make_card()
        hl = QVBoxLayout(health)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(10)

        top = QHBoxLayout()
        ht = QLabel("VPN Client 설치 상태")
        ht.setObjectName("cardTitle")
        top.addWidget(ht)
        top.addStretch(1)
        self.health_badge = QLabel("확인 중…")
        self.health_badge.setObjectName("healthPending")
        top.addWidget(self.health_badge)
        hl.addLayout(top)

        self.health_summary = QLabel("설치 상태를 확인하고 있습니다…")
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
        self.count_skip = QLabel("미검사 0")
        self.count_skip.setObjectName("healthPending")
        for w in (self.count_ok, self.count_warn, self.count_fail, self.count_skip):
            counts_row.addWidget(w)
        counts_row.addStretch(1)
        refresh = secondary_button("다시 확인")
        refresh.clicked.connect(self.refresh_health.emit)
        counts_row.addWidget(refresh)
        hl.addLayout(counts_row)

        self.attention_title = QLabel("확인이 필요한 항목")
        self.attention_title.setObjectName("cardTitle")
        self.attention_title.hide()
        hl.addWidget(self.attention_title)

        self.attention_host = QVBoxLayout()
        self.attention_host.setContentsMargins(0, 0, 0, 0)
        self.attention_host.setSpacing(6)
        hl.addLayout(self.attention_host)

        all_title = QLabel("전체 항목")
        all_title.setObjectName("cardTitle")
        hl.addWidget(all_title)

        self.items_grid = QGridLayout()
        self.items_grid.setContentsMargins(0, 0, 0, 0)
        self.items_grid.setHorizontalSpacing(10)
        self.items_grid.setVerticalSpacing(8)
        hl.addLayout(self.items_grid)

        root.addWidget(health)

        # —— Next steps ——
        hero = make_card()
        hero.setObjectName("heroCard")
        hero_l = QVBoxLayout(hero)
        hero_l.setContentsMargins(20, 18, 20, 18)
        hero_l.setSpacing(10)

        hero_l.addWidget(QLabel("증상별로 점검하거나, 필요한 도구만 실행하세요."))
        hero_l.addWidget(info_row("권장 순서: 사용자 정보 입력 → 이슈별 조치 또는 개별 도구"))

        b0 = primary_button("1. 사용자 정보 입력")
        b0.clicked.connect(self.open_user_info.emit)
        b1 = secondary_button("2. 이슈별 조치")
        b1.clicked.connect(self.open_issues.emit)
        b2 = secondary_button("개별 도구")
        b2.clicked.connect(self.open_tools.emit)
        b3 = secondary_button("프로그램 이용 가이드")
        b3.clicked.connect(self.open_guide.emit)
        hero_l.addWidget(b0)
        hero_l.addWidget(b1)
        hero_l.addWidget(b2)
        hero_l.addWidget(b3)
        hero_l.addWidget(
            info_row("진단·수집 결과는 바탕화면의 F5_VPN_Troubleshoot 폴더에 저장됩니다.")
        )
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

    def _make_item_chip(self, label: str, status: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("healthChip")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(frame)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(8)
        name = QLabel(label)
        name.setWordWrap(False)
        badge = QLabel(_ITEM_STATUS_LABEL.get(status, status))
        badge.setObjectName(_ITEM_STATUS_OBJ.get(status, "healthPending"))
        self._polish(badge)
        row.addWidget(name, stretch=1)
        row.addWidget(badge, alignment=Qt.AlignmentFlag.AlignRight)
        return frame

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

    def set_health_idle(self) -> None:
        self._apply_overall("NotChecked", "설치 상태 확인을 준비합니다…")
        self._set_counts(0, 0, 0, 0)
        self._clear_layout(self.attention_host)
        self.attention_title.hide()
        self._clear_layout(self.items_grid)

    def set_health_pending(self) -> None:
        self.health_badge.setText("확인 중…")
        self.health_badge.setObjectName("healthPending")
        self._polish(self.health_badge)
        self.health_summary.setText("설치 상태를 확인하고 있습니다…")
        self._set_counts(0, 0, 0, 0)
        self._clear_layout(self.attention_host)
        self.attention_title.hide()
        self._clear_layout(self.items_grid)

    def _apply_overall(self, status: str, summary_override: str | None = None) -> None:
        text, obj, default_summary = _OVERALL.get(
            status, _OVERALL["NotChecked"]
        )
        self.health_badge.setText(text)
        self.health_badge.setObjectName(obj)
        self._polish(self.health_badge)
        self.health_summary.setText(summary_override or default_summary)

    def _set_counts(self, ok: int, warn: int, fail: int, skip: int) -> None:
        self.count_ok.setText(f"정상 {ok}")
        self.count_warn.setText(f"주의 {warn}")
        self.count_fail.setText(f"오류 {fail}")
        self.count_skip.setText(f"미검사 {skip}")
        for w in (self.count_ok, self.count_warn, self.count_fail, self.count_skip):
            self._polish(w)

    def set_health(
        self,
        status: str,
        summary: str,
        reasons: list[str],
        items: list | None = None,
    ) -> None:
        status = status or summary or "NotChecked"
        if status in _OVERALL:
            self._apply_overall(status)
        else:
            self._apply_overall("NotChecked")

        self._clear_layout(self.attention_host)
        self._clear_layout(self.items_grid)

        counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
        attention: list = []
        all_items: list = []

        if items:
            for it in items:
                st = getattr(it, "status", "skip")
                counts[st] = counts.get(st, 0) + 1
                label = getattr(it, "label", "") or "항목"
                detail = (getattr(it, "detail", "") or "").strip()
                all_items.append((label, st, detail))
                if st in ("warn", "fail"):
                    attention.append((label, st, detail))

        self._set_counts(
            counts.get("ok", 0),
            counts.get("warn", 0),
            counts.get("fail", 0),
            counts.get("skip", 0),
        )

        if attention:
            self.attention_title.show()
            for label, st, detail in attention:
                self.attention_host.addWidget(self._make_attention_row(label, st, detail))
        else:
            self.attention_title.hide()

        # 2-column glanceable chips for every item
        for idx, (label, st, _detail) in enumerate(all_items):
            chip = self._make_item_chip(label, st)
            self.items_grid.addWidget(chip, idx // 2, idx % 2)

        # Fallback if no item list: show reasons briefly
        if not all_items and reasons:
            for r in reasons[:3]:
                if not r or "정상으로 보입니다" in r:
                    continue
                self.attention_title.show()
                self.attention_host.addWidget(
                    self._make_attention_row("참고", "warn", r)
                )
