"""Home page — install health (Healthy/Warning/Unhealthy) + entry points."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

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
        root.setSpacing(16)

        root.addWidget(
            page_header(
                "F5 SSL VPN 트러블슈팅",
                "설치 상태를 자동 확인합니다. 조치 전 사용자 정보를 입력해 주세요.",
            )
        )

        health = make_card()
        hl = QVBoxLayout(health)
        hl.setContentsMargins(16, 16, 16, 16)
        hl.setSpacing(8)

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

        self.health_items_host = QVBoxLayout()
        self.health_items_host.setSpacing(4)
        hl.addLayout(self.health_items_host)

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
        hero_l.setContentsMargins(20, 20, 20, 20)
        hero_l.setSpacing(12)

        hero_l.addWidget(QLabel("증상별로 점검하거나, 개별 도구로 필요한 조치만 실행하세요."))
        hero_l.addWidget(info_row("순서: 사용자 정보 입력 → 이슈별 조치 또는 개별 도구"))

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
        root.addWidget(hero)

        tip = make_card()
        tip_l = QVBoxLayout(tip)
        tip_l.setContentsMargins(16, 16, 16, 16)
        title = QLabel("시작 전 확인")
        title.setObjectName("cardTitle")
        tip_l.addWidget(title)
        tip_l.addWidget(info_row("• 관리자 권한으로 실행"))
        tip_l.addWidget(info_row("• 브라우저 모두 종료"))
        tip_l.addWidget(info_row("• 이슈별 조치·복구는 사용자 정보 입력 후"))
        tip_l.addWidget(info_row("• 환경 분석·스냅샷 등 수집은 개별 도구에서 바로 가능"))
        tip_l.addWidget(info_row("• 결과는 바탕화면 F5_VPN_Troubleshoot 폴더에 저장"))
        root.addWidget(tip)
        root.addStretch(1)

    def _clear_items(self) -> None:
        while self.health_items_host.count():
            item = self.health_items_host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def set_health_idle(self) -> None:
        self.health_badge.setText("Not Checked")
        self.health_badge.setObjectName("healthPending")
        self.health_badge.style().unpolish(self.health_badge)
        self.health_badge.style().polish(self.health_badge)
        self.health_summary.setText("설치 상태 확인을 준비합니다…")
        self.health_reasons.setText("")
        self._clear_items()

    def set_health_pending(self) -> None:
        self.health_badge.setText("확인 중…")
        self.health_badge.setObjectName("healthPending")
        self.health_badge.style().unpolish(self.health_badge)
        self.health_badge.style().polish(self.health_badge)
        self.health_summary.setText("설치 상태를 확인하고 있습니다…")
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
                "설치 구성은 대체로 정상이나 주의가 필요한 항목이 있습니다. "
                "VPN 연결 가능 여부는 별도 확인이 필요합니다."
            )
        elif status == "Unhealthy":
            self.health_badge.setText("Unhealthy")
            self.health_badge.setObjectName("healthBad")
            self.health_summary.setText("설치 상태에 문제가 있습니다. 아래를 확인하세요.")
        else:
            self.health_badge.setText("Not Checked")
            self.health_badge.setObjectName("healthPending")
            self.health_summary.setText("아직 설치 상태를 확인하지 않았습니다.")
        self.health_badge.style().unpolish(self.health_badge)
        self.health_badge.style().polish(self.health_badge)

        self._clear_items()
        if items:
            for it in items:
                label = getattr(it, "label", "")
                st = getattr(it, "status", "skip")
                detail = getattr(it, "detail", "")
                row = QHBoxLayout()
                name = QLabel(label)
                name.setObjectName("muted")
                badge = QLabel(_ITEM_STATUS_LABEL.get(st, st))
                badge.setObjectName(_ITEM_STATUS_OBJ.get(st, "healthPending"))
                badge.style().unpolish(badge)
                badge.style().polish(badge)
                det = QLabel(detail)
                det.setObjectName("muted")
                det.setWordWrap(True)
                row.addWidget(name, stretch=2)
                row.addWidget(badge)
                row.addWidget(det, stretch=3)
                wrap = QWidget()
                wrap.setLayout(row)
                self.health_items_host.addWidget(wrap)

        # Reasons: for Warning/Unhealthy show non-summary lines
        show = [r for r in reasons if r and "정상으로 보입니다" not in r]
        if status == "Warning":
            show = [r for r in show if "주의가 필요" not in r]
        if show:
            self.health_reasons.setText("\n".join(f"· {r}" for r in show[:8]))
        else:
            self.health_reasons.setText("")
