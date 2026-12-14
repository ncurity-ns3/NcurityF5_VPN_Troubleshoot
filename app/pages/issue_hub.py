"""Symptom selection — wizard step 2. Select then start diagnosis."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.user_symptoms import FULL_SCAN, get_symptoms_by_group
from app.widgets import info_row, make_card, secondary_button


class _SymptomCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, symptom_id: str, title: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.symptom_id = symptom_id
        self.setObjectName("healthChip")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._selected = False

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 9, 12, 9)
        row.setSpacing(10)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        self._title = QLabel(title)
        self._title.setStyleSheet("font-size: 13px; font-weight: 600;")
        self._title.setWordWrap(True)
        left.addWidget(self._title)

        if hint:
            h_lbl = QLabel(hint)
            h_lbl.setObjectName("muted")
            h_lbl.setStyleSheet("font-size: 11px;")
            h_lbl.setWordWrap(True)
            left.addWidget(h_lbl)

        row.addLayout(left, stretch=1)
        self._mark = QLabel("")
        self._mark.setFixedWidth(18)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._mark, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.set_selected(False)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        if selected:
            self.setStyleSheet(
                "QFrame#healthChip { border: 2px solid #0260EA; background: #EFF6FF; border-radius: 6px; }"
            )
            self._mark.setText("✓")
            self._mark.setStyleSheet("color: #0260EA; font-weight: 700;")
        else:
            self.setStyleSheet("")
            self._mark.setText("")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.symptom_id)
        super().mouseReleaseEvent(event)


class IssueHubPage(QWidget):
    run_symptom = pyqtSignal(str)
    back_requested = pyqtSignal()
    save_blank_hint = pyqtSignal()  # kept for compatibility

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected_id = ""
        self._cards: dict[str, _SymptomCard] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        wrapper = QWidget()
        w_lay = QHBoxLayout(wrapper)
        w_lay.setContentsMargins(0, 0, 0, 0)

        host = QWidget()
        host.setMaximumWidth(960)
        layout = QVBoxLayout(host)
        layout.setSpacing(10)
        layout.setContentsMargins(4, 4, 8, 0)

        layout.addWidget(
            info_row(
                "해당하는 증상을 선택한 뒤 아래 [진단 시작]을 누르세요. "
                "지금은 바로 실행되지 않습니다."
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
                card = _SymptomCard(sym.id, sym.title, sym.hint)
                card.clicked.connect(self._on_select)
                self._cards[sym.id] = card
                if len(items) == 1:
                    grid.addWidget(card, 0, 0)
                else:
                    grid.addWidget(card, i // 2, i % 2)
            layout.addWidget(grid_host)

        # Full scan as explicit selectable option (not other_error)
        unk_title = QLabel("증상을 모를 때")
        unk_title.setObjectName("muted")
        unk_title.setStyleSheet("font-size: 12px; font-weight: 700; margin-top: 4px;")
        layout.addWidget(unk_title)
        full_card = _SymptomCard(
            FULL_SCAN.id,
            "어떤 문제인지 모르겠어요",
            "PC 설정을 변경하지 않고 VPN 관련 상태를 점검합니다.",
        )
        full_card.clicked.connect(self._on_select)
        self._cards[FULL_SCAN.id] = full_card
        layout.addWidget(full_card)

        self.selection_lbl = QLabel("선택된 증상: 없음")
        self.selection_lbl.setObjectName("muted")
        self.selection_lbl.setWordWrap(True)
        layout.addWidget(self.selection_lbl)

        layout.addStretch(1)
        w_lay.addWidget(host, stretch=1)
        scroll.setWidget(wrapper)
        outer.addWidget(scroll, stretch=1)

        btn_bar = make_card()
        ab = QHBoxLayout(btn_bar)
        ab.setContentsMargins(12, 10, 12, 10)
        ab.setSpacing(10)
        self.back_btn = secondary_button("이전")
        self.back_btn.clicked.connect(self.back_requested.emit)
        ab.addWidget(self.back_btn)
        ab.addStretch(1)
        self.start_btn = QPushButton("진단 시작")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._on_start)
        ab.addWidget(self.start_btn)
        outer.addWidget(btn_bar)

    def clear_selection(self) -> None:
        self._selected_id = ""
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("선택된 증상: 없음")
        self.start_btn.setEnabled(False)

    def selected_symptom_id(self) -> str:
        return self._selected_id

    def _on_select(self, symptom_id: str) -> None:
        self._selected_id = symptom_id
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        title = self._cards[symptom_id]._title.text()  # noqa: SLF001
        self.selection_lbl.setText(f"선택된 증상: {title}")
        self.start_btn.setEnabled(True)

    def _on_start(self) -> None:
        if self._selected_id:
            self.run_symptom.emit(self._selected_id)
