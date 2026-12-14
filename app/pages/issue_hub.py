"""Issue hub — enterprise compact 4-group, 12-symptom layout + primary full scan."""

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

from app.user_symptoms import FULL_SCAN, get_symptoms_by_group
from app.widgets import info_row, make_card, page_header, primary_button, secondary_button


class _SymptomCard(QFrame):
    clicked = pyqtSignal()

    def __init__(self, title: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("healthChip")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 9, 12, 9)
        row.setSpacing(10)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-size: 13px; font-weight: 600;")
        t_lbl.setWordWrap(True)
        left.addWidget(t_lbl)

        if hint:
            h_lbl = QLabel(hint)
            h_lbl.setObjectName("muted")
            h_lbl.setStyleSheet("font-size: 11px;")
            h_lbl.setWordWrap(True)
            left.addWidget(h_lbl)

        row.addLayout(left, stretch=1)

        arrow = QLabel("›")
        arrow.setObjectName("muted")
        arrow.setStyleSheet("font-size: 16px; font-weight: 600;")
        row.addWidget(arrow, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class IssueHubPage(QWidget):
    run_symptom = pyqtSignal(str)
    save_blank_hint = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 16)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        # Wrapper keeps content width comfortable even when maximized
        wrapper = QWidget()
        w_lay = QHBoxLayout(wrapper)
        w_lay.setContentsMargins(0, 0, 0, 0)

        host = QWidget()
        host.setMaximumWidth(960)
        layout = QVBoxLayout(host)
        layout.setSpacing(10)
        layout.setContentsMargins(0, 0, 8, 0)

        layout.addWidget(
            page_header(
                "VPN 문제 해결",
                "지금 겪고 있는 증상을 선택하면 관련 항목을 자동으로 진단합니다. "
                "잘 모르겠으면 아래 전체 점검을 이용하세요.",
            )
        )

        for grp, items in get_symptoms_by_group():
            sec_title = QLabel(grp.title)
            sec_title.setObjectName("muted")
            sec_title.setStyleSheet("font-size: 12px; font-weight: 700; margin-top: 4px;")
            layout.addWidget(sec_title)

            grid_host = QWidget()
            grid = QGridLayout(grid_host)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(8)
            grid.setColumnStretch(0, 1)
            if len(items) > 1:
                grid.setColumnStretch(1, 1)

            for i, sym in enumerate(items):
                card = _SymptomCard(sym.title, sym.hint)
                card.clicked.connect(lambda sid=sym.id: self.run_symptom.emit(sid))
                if len(items) == 1:
                    grid.addWidget(card, 0, 0)
                else:
                    grid.addWidget(card, i // 2, i % 2)
            layout.addWidget(grid_host)

        # Full scan primary action + workdir shortcut
        action_bar = make_card()
        ab_lay = QHBoxLayout(action_bar)
        ab_lay.setContentsMargins(14, 10, 14, 10)
        ab_lay.setSpacing(10)

        full_btn = primary_button(f"{FULL_SCAN.title}")
        full_btn.setToolTip(FULL_SCAN.hint)
        full_btn.clicked.connect(lambda: self.run_symptom.emit(FULL_SCAN.id))
        ab_lay.addWidget(full_btn)

        ab_lay.addWidget(info_row(FULL_SCAN.hint), stretch=1)

        save_btn = secondary_button("작업 폴더 열기")
        save_btn.clicked.connect(self.save_blank_hint.emit)
        ab_lay.addWidget(save_btn)
        layout.addWidget(action_bar)

        layout.addStretch(1)
        w_lay.addWidget(host, stretch=1)
        w_lay.addStretch(0)
        scroll.setWidget(wrapper)
        outer.addWidget(scroll)
