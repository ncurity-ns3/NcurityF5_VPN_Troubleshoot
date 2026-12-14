"""Symptom selection — wizard step 2 with optional pre-diagnosis questions."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.diag_context import (
    clear_diag_context,
    get_diag_context,
    set_access_path,
    set_internal_target,
    set_vpn_link_answer,
)
from app.user_symptoms import FULL_SCAN, get_symptom, get_symptoms_by_group
from app.widgets import info_row, make_card, primary_button, secondary_button


class _SymptomCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, symptom_id: str, title: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.symptom_id = symptom_id
        self.setObjectName("healthChip")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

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
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        host = QWidget()
        host.setMaximumWidth(960)
        layout = QVBoxLayout(host)
        layout.setSpacing(10)
        layout.setContentsMargins(4, 4, 8, 4)
        layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinAndMaxSize)

        layout.addWidget(
            info_row("현재 겪고 있는 문제를 선택하고 [진단 시작]을 눌러주세요.")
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

        unk_title = QLabel("증상을 모를 때")
        unk_title.setObjectName("muted")
        unk_title.setStyleSheet("font-size: 12px; font-weight: 700; margin-top: 4px;")
        layout.addWidget(unk_title)
        full_card = _SymptomCard(FULL_SCAN.id, FULL_SCAN.title, FULL_SCAN.hint)
        full_card.clicked.connect(self._on_select)
        self._cards[FULL_SCAN.id] = full_card
        layout.addWidget(full_card)

        # —— Pre-diagnosis questions (shown conditionally) ——
        self.precheck = make_card()
        self.precheck.hide()
        pc = QVBoxLayout(self.precheck)
        pc.setContentsMargins(14, 12, 14, 12)
        pc.setSpacing(10)
        self.precheck_title = QLabel("진단 전 추가 확인")
        self.precheck_title.setObjectName("cardTitle")
        pc.addWidget(self.precheck_title)
        self.precheck_sub = QLabel("")
        self.precheck_sub.setObjectName("muted")
        self.precheck_sub.setWordWrap(True)
        pc.addWidget(self.precheck_sub)

        self.link_block = QWidget()
        lb = QVBoxLayout(self.link_block)
        lb.setContentsMargins(0, 0, 0, 0)
        lb.setSpacing(4)
        lb.addWidget(QLabel("현재 VPN에 연결되어 있나요?"))
        self.link_group = QButtonGroup(self)
        self.radio_link_yes = QRadioButton("네, 연결되어 있어요.")
        self.radio_link_no = QRadioButton("아니요, 연결을 종료했어요.")
        self.radio_link_unk = QRadioButton("잘 모르겠어요.")
        for i, r in enumerate((self.radio_link_yes, self.radio_link_no, self.radio_link_unk)):
            self.link_group.addButton(r, i)
            lb.addWidget(r)
        hint_l = QLabel("현재 연결 상태와 선택하신 답을 함께 참고한 뒤 검사를 진행합니다.")
        hint_l.setObjectName("muted")
        hint_l.setWordWrap(True)
        lb.addWidget(hint_l)
        pc.addWidget(self.link_block)

        self.path_block = QWidget()
        pb = QVBoxLayout(self.path_block)
        pb.setContentsMargins(0, 0, 0, 0)
        pb.setSpacing(4)
        pb.addWidget(QLabel("주로 어떻게 연결을 시도하나요?"))
        self.path_group = QButtonGroup(self)
        self.radio_path_client = QRadioButton("VPN 프로그램")
        self.radio_path_browser = QRadioButton("웹 브라우저")
        self.radio_path_both = QRadioButton("둘 다 / 잘 모르겠어요")
        for i, r in enumerate((self.radio_path_client, self.radio_path_browser, self.radio_path_both)):
            self.path_group.addButton(r, i)
            pb.addWidget(r)
        pc.addWidget(self.path_block)

        self.target_block = QWidget()
        tb = QVBoxLayout(self.target_block)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(6)
        tb.addWidget(QLabel("접속되지 않는 업무 시스템의 주소를 입력해 주세요. (선택)"))
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("예: https://portal.company.com 또는 10.0.0.20:443")
        tb.addWidget(self.target_edit)
        self.target_unknown = QCheckBox("접속 주소를 모르겠어요")
        self.target_unknown.toggled.connect(self._on_target_unknown)
        tb.addWidget(self.target_unknown)
        t_hint = QLabel("주소를 모르는 경우에도 기본 VPN 및 네트워크 상태를 점검할 수 있습니다.")
        t_hint.setObjectName("muted")
        t_hint.setWordWrap(True)
        tb.addWidget(t_hint)
        self.target_err = QLabel("")
        self.target_err.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.target_err.hide()
        tb.addWidget(self.target_err)
        pc.addWidget(self.target_block)

        layout.addWidget(self.precheck)

        scroll.setWidget(host)
        outer.addWidget(scroll, stretch=1)

        btn_bar = make_card()
        ab = QVBoxLayout(btn_bar)
        ab.setContentsMargins(12, 10, 12, 10)
        ab.setSpacing(8)
        self.selection_lbl = QLabel("선택된 증상: 없음")
        self.selection_lbl.setObjectName("muted")
        self.selection_lbl.setWordWrap(True)
        ab.addWidget(self.selection_lbl)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.back_btn = secondary_button("이전")
        self.back_btn.clicked.connect(self.back_requested.emit)
        row.addWidget(self.back_btn)
        row.addStretch(1)
        self.start_btn = primary_button("진단 시작")
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._on_start)
        row.addWidget(self.start_btn)
        ab.addLayout(row)
        outer.addWidget(btn_bar)

    def clear_selection(self) -> None:
        self._selected_id = ""
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("선택된 증상: 없음")
        self.start_btn.setEnabled(False)
        self.precheck.hide()
        self.target_edit.clear()
        self.target_unknown.setChecked(False)
        self.target_err.hide()
        for g in (self.link_group, self.path_group):
            btn = g.checkedButton()
            if btn:
                g.setExclusive(False)
                btn.setChecked(False)
                g.setExclusive(True)
        clear_diag_context()

    def selected_symptom_id(self) -> str:
        return self._selected_id

    def _on_target_unknown(self, checked: bool) -> None:
        self.target_edit.setEnabled(not checked)
        if checked:
            self.target_edit.clear()
            self.target_err.hide()

    def _on_select(self, symptom_id: str) -> None:
        self._selected_id = symptom_id
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        title = self._cards[symptom_id]._title.text()  # noqa: SLF001
        self.selection_lbl.setText(f"선택된 증상: {title}")
        self.start_btn.setEnabled(True)
        self._update_precheck(symptom_id)

    def _update_precheck(self, symptom_id: str) -> None:
        sym = FULL_SCAN if symptom_id == FULL_SCAN.id else get_symptom(symptom_id)
        if not sym:
            self.precheck.hide()
            return
        need = bool(
            getattr(sym, "needs_vpn_link_question", False)
            or getattr(sym, "needs_internal_target", False)
            or getattr(sym, "needs_access_path", False)
        )
        if not need:
            self.precheck.hide()
            return
        self.precheck_sub.setText(sym.title)
        self.link_block.setVisible(bool(getattr(sym, "needs_vpn_link_question", False)))
        self.target_block.setVisible(bool(getattr(sym, "needs_internal_target", False)))
        self.path_block.setVisible(bool(getattr(sym, "needs_access_path", False)))
        self.precheck.show()

    def _apply_precheck_to_context(self) -> bool:
        """Persist answers into diag_context. Return False if validation fails."""
        sym = FULL_SCAN if self._selected_id == FULL_SCAN.id else get_symptom(self._selected_id)
        if not sym:
            return True

        if getattr(sym, "needs_vpn_link_question", False):
            if self.radio_link_yes.isChecked():
                set_vpn_link_answer("connected")
            elif self.radio_link_no.isChecked():
                set_vpn_link_answer("disconnected")
            else:
                set_vpn_link_answer("unknown")

        if getattr(sym, "needs_access_path", False):
            if self.radio_path_browser.isChecked():
                set_access_path("browser")
            elif self.radio_path_client.isChecked():
                set_access_path("client")
            else:
                set_access_path("both")

        if getattr(sym, "needs_internal_target", False):
            self.target_err.hide()
            if self.target_unknown.isChecked():
                set_internal_target("", unknown=True)
            else:
                err = set_internal_target(self.target_edit.text(), unknown=False)
                if err:
                    self.target_err.setText(err)
                    self.target_err.show()
                    return False
        return True

    def _on_start(self) -> None:
        if not self._selected_id:
            return
        if not self._apply_precheck_to_context():
            return
        self.run_symptom.emit(self._selected_id)
