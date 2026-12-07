"""Home page — compact health status + one-click full scan."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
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
    "skip": "healthPending",
}
_ITEM_STATUS_LABEL = {
    "ok": "정상",
    "warn": "주의",
    "fail": "오류",
    "skip": "미검사",
}


def _short(text: str, limit: int = 72) -> str:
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
    run_full_scan = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        root.addWidget(
            page_header(
                "F5 SSL VPN 트러블슈팅",
                "설치 상태를 자동 확인합니다. 아래 버튼으로 전체 점검을 한 번에 실행할 수 있습니다.",
            )
        )

        health = make_card()
        hl = QVBoxLayout(health)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(6)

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

        self.health_counts = QLabel("")
        self.health_counts.setObjectName("muted")
        hl.addWidget(self.health_counts)

        items_scroll = QScrollArea()
        items_scroll.setWidgetResizable(True)
        items_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        items_scroll.setMaximumHeight(200)
        items_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        items_host = QWidget()
        self.health_items_host = QVBoxLayout(items_host)
        self.health_items_host.setContentsMargins(0, 0, 0, 0)
        self.health_items_host.setSpacing(6)
        items_scroll.setWidget(items_host)
        hl.addWidget(items_scroll)

        self.health_reasons = QLabel("")
        self.health_reasons.setObjectName("muted")
        self.health_reasons.setWordWrap(True)
        hl.addWidget(self.health_reasons)

        row = QHBoxLayout()
        refresh = secondary_button("다시 확인")
        refresh.clicked.connect(self.refresh_health.emit)
        row.addWidget(refresh)
        row.addStretch(1)
        hl.addLayout(row)
        root.addWidget(health)

        hero = make_card()
        hero.setObjectName("heroCard")
        hero_l = QVBoxLayout(hero)
        hero_l.setContentsMargins(20, 18, 20, 18)
        hero_l.setSpacing(10)

        hero_l.addWidget(info_row("사용자 정보 입력 후, 전체 점검을 한 번에 실행하세요."))

        b_full = primary_button("전체 점검 한 번에 실행")
        b_full.setMinimumHeight(44)
        b_full.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        b_full.clicked.connect(self.run_full_scan.emit)
        hero_l.addWidget(b_full)

        b0 = secondary_button("사용자 정보 입력")
        b0.clicked.connect(self.open_user_info.emit)
        b1 = secondary_button("이슈별 조치 (증상 선택)")
        b1.clicked.connect(self.open_issues.emit)
        b2 = secondary_button("개별 도구")
        b2.clicked.connect(self.open_tools.emit)
        b3 = secondary_button("프로그램 이용 가이드")
        b3.clicked.connect(self.open_guide.emit)
        hero_l.addWidget(b0)
        hero_l.addWidget(b1)
        hero_l.addWidget(b2)
        hero_l.addWidget(b3)
        root.addWidget(hero)

        tip = make_card()
        tip_l = QVBoxLayout(tip)
        tip_l.setContentsMargins(16, 14, 16, 14)
        title = QLabel("시작 전 확인")
        title.setObjectName("cardTitle")
        tip_l.addWidget(title)
        tip_l.addWidget(info_row("관리자 권한 · 브라우저 종료 · 결과는 바탕화면 F5_VPN_Troubleshoot"))
        root.addWidget(tip)
        root.addStretch(1)

    def _clear_items(self) -> None:
        while self.health_items_host.count():
            item = self.health_items_host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _polish(self, label: QLabel) -> None:
        label.style().unpolish(label)
        label.style().polish(label)

    def set_health_idle(self) -> None:
        self.health_badge.setText("Not Checked")
        self.health_badge.setObjectName("healthPending")
        self._polish(self.health_badge)
        self.health_summary.setText("설치 상태 확인을 준비합니다…")
        self.health_counts.setText("")
        self.health_reasons.setText("")
        self._clear_items()

    def set_health_pending(self) -> None:
        self.health_badge.setText("확인 중…")
        self.health_badge.setObjectName("healthPending")
        self._polish(self.health_badge)
        self.health_summary.setText("설치 상태를 확인하고 있습니다…")
        self.health_counts.setText("")
        self.health_reasons.setText("")
        self._clear_items()

    def set_health(
        self,
        status: str,
        summary: str,
        reasons: list[str],
        items: list | None = None,
    ) -> None:
        status = status or summary or "NotChecked"
        if status == "Healthy":
            self.health_badge.setText("Healthy")
            self.health_badge.setObjectName("healthOk")
            self.health_summary.setText("Edge Client 설치 및 관련 구성이 정상으로 보입니다.")
        elif status == "Warning":
            self.health_badge.setText("Warning")
            self.health_badge.setObjectName("healthWarn")
            self.health_summary.setText(
                "주의가 필요한 항목이 있습니다. VPN 연결 가능 여부는 별도 확인이 필요합니다."
            )
        elif status == "Unhealthy":
            self.health_badge.setText("Unhealthy")
            self.health_badge.setObjectName("healthBad")
            self.health_summary.setText("설치 상태에 문제가 있습니다. 아래를 확인하세요.")
        else:
            self.health_badge.setText("Not Checked")
            self.health_badge.setObjectName("healthPending")
            self.health_summary.setText("아직 설치 상태를 확인하지 않았습니다.")
        self._polish(self.health_badge)

        self._clear_items()
        counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
        if items:
            for it in items:
                st = getattr(it, "status", "skip")
                counts[st] = counts.get(st, 0) + 1
                label = getattr(it, "label", "")
                detail = _short(getattr(it, "detail", ""), 80)

                block = QWidget()
                vl = QVBoxLayout(block)
                vl.setContentsMargins(0, 0, 0, 0)
                vl.setSpacing(2)

                head = QHBoxLayout()
                name = QLabel(label)
                name.setObjectName("cardTitle")
                name.setWordWrap(False)
                badge = QLabel(_ITEM_STATUS_LABEL.get(st, st))
                badge.setObjectName(_ITEM_STATUS_OBJ.get(st, "healthPending"))
                self._polish(badge)
                head.addWidget(name, stretch=1)
                head.addWidget(badge, alignment=Qt.AlignmentFlag.AlignRight)
                vl.addLayout(head)

                if detail and detail not in ("정상", "OK", label):
                    det = QLabel(detail)
                    det.setObjectName("muted")
                    det.setWordWrap(True)
                    vl.addWidget(det)

                self.health_items_host.addWidget(block)

        self.health_counts.setText(
            f"정상 {counts.get('ok', 0)} · 주의 {counts.get('warn', 0)} · "
            f"오류 {counts.get('fail', 0)} · 미검사 {counts.get('skip', 0)}"
        )

        show = [r for r in reasons if r and "정상으로 보입니다" not in r and "주의가 필요" not in r]
        if show:
            self.health_reasons.setText("\n".join(f"· {_short(r, 100)}" for r in show[:4]))
        else:
            self.health_reasons.setText("")
