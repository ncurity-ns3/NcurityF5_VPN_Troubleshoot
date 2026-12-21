"""Symptom selection — list + optional pre-check subpage (wizard step 2)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.diag_context import (
    SLOW_SCOPE_CONNECT,
    SLOW_SCOPE_INTERNAL,
    SLOW_SCOPE_INTERNET,
    SLOW_SCOPE_UNKNOWN,
    clear_diag_context,
    set_access_path,
    set_internal_target,
    set_slow_scope,
    set_vpn_link_answer,
)
from app.user_symptoms import FULL_SCAN, get_symptom, get_symptoms_by_group
from app.widgets import info_row, make_card, primary_button, secondary_button

# Symptoms that assume an active VPN before destination checks make sense.
# Matches diagnose._VPN_PREMISED_SYMPTOMS (engine gate stays separate).
_VPN_PREMISED_UI = frozenset({"no_internet_after", "no_internal", "slow"})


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

    def set_related(self, related: bool) -> None:
        self._related = related
        self.set_selected(getattr(self, "_selected_now", False))

    def set_selected(self, selected: bool) -> None:
        self._selected_now = selected
        self._mark.setFixedWidth(18)
        if not selected and getattr(self, "_related", False):
            self.setStyleSheet(
                "QFrame#healthChip { border: 1px dashed #0260EA; border-radius: 6px; }"
            )
            self._mark.setFixedWidth(32)
            self._mark.setText("관련")
            self._mark.setStyleSheet("color: #0260EA; font-size: 11px; font-weight: 700;")
            return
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
    save_blank_hint = pyqtSignal()
    goto_connect_check = pyqtSignal()  # VPN 연결 문제 검사로 이동

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected_id = ""
        self._cards: dict[str, _SymptomCard] = {}
        self._answers: dict[str, str] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        self.stack.addWidget(self._build_list_page())
        self.stack.addWidget(self._build_precheck_page())
        self.stack.setCurrentIndex(0)

    # ----- list page -----
    def _build_list_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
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
        layout.addWidget(info_row("현재 겪고 있는 문제를 선택해 주세요."))

        self.home_guidance = QFrame()
        self.home_guidance.setObjectName("healthAttention")
        guidance_layout = QVBoxLayout(self.home_guidance)
        guidance_layout.setContentsMargins(12, 10, 12, 10)
        guidance_layout.setSpacing(4)
        guidance_title = QLabel("홈 화면에서 발견된 항목")
        guidance_title.setObjectName("cardTitle")
        guidance_layout.addWidget(guidance_title)
        self.home_guidance_text = QLabel("")
        self.home_guidance_text.setWordWrap(True)
        self.home_guidance_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        guidance_layout.addWidget(self.home_guidance_text)
        self.home_guidance.hide()
        layout.addWidget(self.home_guidance)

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
        self.back_btn = secondary_button("이전")
        self.back_btn.clicked.connect(self.back_requested.emit)
        row.addWidget(self.back_btn)
        row.addStretch(1)
        self.start_btn = primary_button("점검 시작")
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._on_primary)
        row.addWidget(self.start_btn)
        ab.addLayout(row)
        outer.addWidget(btn_bar)
        return page

    # ----- precheck page -----
    def _build_precheck_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(10)

        step = QLabel("2단계 · 증상 선택")
        step.setObjectName("muted")
        outer.addWidget(step)
        self.pre_title = QLabel("")
        self.pre_title.setObjectName("pageTitle")
        self.pre_title.setWordWrap(True)
        outer.addWidget(self.pre_title)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #E2E8F0;")
        outer.addWidget(line)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        self.pre_body = QVBoxLayout(body)
        self.pre_body.setContentsMargins(4, 8, 4, 8)
        self.pre_body.setSpacing(14)

        # Access path
        self.path_block = make_card()
        pb = QVBoxLayout(self.path_block)
        pb.setContentsMargins(16, 14, 16, 14)
        pb.setSpacing(10)
        pb.addWidget(QLabel("어떤 방법으로 VPN에 접속하고 있나요?"))
        self.path_group = QButtonGroup(self)
        self.radio_path_client = QRadioButton("VPN 프로그램을 사용해요")
        self.radio_path_browser = QRadioButton("웹 브라우저에서 접속해요")
        self.radio_path_unk = QRadioButton("잘 모르겠어요")
        for i, r in enumerate((self.radio_path_client, self.radio_path_browser, self.radio_path_unk)):
            r.setMinimumHeight(36)
            self.path_group.addButton(r, i)
            pb.addWidget(r)
        self.pre_body.addWidget(self.path_block)

        # VPN link
        self.link_block = make_card()
        lb = QVBoxLayout(self.link_block)
        lb.setContentsMargins(16, 14, 16, 14)
        lb.setSpacing(10)
        lb.addWidget(QLabel("현재 VPN에 연결되어 있나요?"))
        self.link_group = QButtonGroup(self)
        self.radio_link_yes = QRadioButton("네, 연결되어 있어요")
        self.radio_link_no = QRadioButton("아니요, 연결되어 있지 않아요")
        self.radio_link_unk = QRadioButton("잘 모르겠어요")
        for i, r in enumerate((self.radio_link_yes, self.radio_link_no, self.radio_link_unk)):
            r.setMinimumHeight(36)
            self.link_group.addButton(r, i)
            lb.addWidget(r)
            r.toggled.connect(self._on_vpn_link_changed)
        self.pre_body.addWidget(self.link_block)

        # Shown when a VPN-premised symptom is marked disconnected
        self.disconnect_guide = make_card()
        dg = QVBoxLayout(self.disconnect_guide)
        dg.setContentsMargins(16, 14, 16, 14)
        dg.setSpacing(8)
        self.disconnect_guide_title = QLabel("VPN 연결 후 다시 점검해 주세요")
        self.disconnect_guide_title.setObjectName("cardTitle")
        self.disconnect_guide_title.setWordWrap(True)
        dg.addWidget(self.disconnect_guide_title)
        self.disconnect_guide_body = QLabel(
            "이 문제는 VPN이 연결된 상태에서 확인해요.\n"
            "VPN에 연결한 뒤 이 화면에서 연결 상태를 ‘연결되어 있어요’로 바꾼 다음 "
            "점검을 시작해 주세요.\n"
            "연결 자체가 안 되면 아래 버튼으로 연결 문제를 점검할 수 있어요."
        )
        self.disconnect_guide_body.setWordWrap(True)
        dg.addWidget(self.disconnect_guide_body)
        self.disconnect_guide.hide()
        self.pre_body.addWidget(self.disconnect_guide)

        # Slow symptom scope
        self.slow_scope_block = make_card()
        sb = QVBoxLayout(self.slow_scope_block)
        sb.setContentsMargins(16, 14, 16, 14)
        sb.setSpacing(10)
        sb.addWidget(QLabel("어떤 상황에서 속도가 느려지나요?"))
        self.slow_scope_group = QButtonGroup(self)
        self.radio_slow_connect = QRadioButton("VPN에 연결하는 데 오래 걸려요.")
        self.radio_slow_internet = QRadioButton("VPN 연결 후 인터넷이 느려요.")
        self.radio_slow_internal = QRadioButton("사내 업무 시스템이 느려요.")
        self.radio_slow_unknown = QRadioButton("잘 모르겠어요.")
        for i, r in enumerate(
            (
                self.radio_slow_connect,
                self.radio_slow_internet,
                self.radio_slow_internal,
                self.radio_slow_unknown,
            )
        ):
            r.setMinimumHeight(36)
            self.slow_scope_group.addButton(r, i)
            sb.addWidget(r)
            r.toggled.connect(self._on_slow_scope_changed)
        self.pre_body.addWidget(self.slow_scope_block)

        # Internal target (no_internal always; slow only when "사내 업무 시스템이 느려요")
        self.target_block = make_card()
        tb = QVBoxLayout(self.target_block)
        tb.setContentsMargins(16, 14, 16, 14)
        tb.setSpacing(8)
        self.target_prompt = QLabel("접속되지 않는 업무 시스템의 주소를 입력해 주세요.")
        tb.addWidget(self.target_prompt)
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("예: https://portal.company.com 또는 10.0.0.20:443")
        tb.addWidget(self.target_edit)
        self.target_hint = QLabel("주소를 모르면 입력하지 않고 진행해도 돼요.")
        self.target_hint.setObjectName("muted")
        self.target_hint.setWordWrap(True)
        tb.addWidget(self.target_hint)
        self.target_err = QLabel("")
        self.target_err.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.target_err.hide()
        tb.addWidget(self.target_err)
        self.pre_body.addWidget(self.target_block)

        self.pre_err = QLabel("")
        self.pre_err.setStyleSheet("color: #DC2626;")
        self.pre_err.setWordWrap(True)
        self.pre_err.hide()
        self.pre_body.addWidget(self.pre_err)
        self.pre_body.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

        btn_bar = make_card()
        br = QHBoxLayout(btn_bar)
        br.setContentsMargins(12, 10, 12, 10)
        self.pre_back = secondary_button("이전")
        self.pre_back.clicked.connect(self._back_to_list)
        br.addWidget(self.pre_back)
        br.addStretch(1)
        self.pre_connect_check = secondary_button("VPN 연결 문제 검사하기")
        self.pre_connect_check.clicked.connect(self.goto_connect_check.emit)
        self.pre_connect_check.hide()
        br.addWidget(self.pre_connect_check)
        self.pre_start = primary_button("점검 시작")
        self.pre_start.clicked.connect(self._on_pre_start)
        br.addWidget(self.pre_start)
        outer.addWidget(btn_bar)
        return page

    def _symptom(self):
        if self._selected_id == FULL_SCAN.id:
            return FULL_SCAN
        return get_symptom(self._selected_id)

    def _needs_precheck(self, symptom_id: str) -> bool:
        sym = FULL_SCAN if symptom_id == FULL_SCAN.id else get_symptom(symptom_id)
        if not sym:
            return False
        return bool(
            getattr(sym, "needs_vpn_link_question", False)
            or getattr(sym, "needs_internal_target", False)
            or getattr(sym, "needs_access_path", False)
            or getattr(sym, "needs_slow_scope", False)
        )

    def clear_selection(self) -> None:
        self._selected_id = ""
        self._answers.clear()
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("선택된 증상: 없음")
        self.start_btn.setEnabled(False)
        self.start_btn.setText("점검 시작")
        self.stack.setCurrentIndex(0)
        self.target_edit.clear()
        self.target_err.hide()
        self.pre_err.hide()
        for g in (self.link_group, self.path_group, self.slow_scope_group):
            btn = g.checkedButton()
            if btn:
                g.setExclusive(False)
                btn.setChecked(False)
                g.setExclusive(True)
        clear_diag_context()

    def selected_symptom_id(self) -> str:
        return self._selected_id

    def show_home_findings(self, text: str, related_ids: list[str]) -> None:
        """Show findings from the home screen and mark related symptoms without selecting one."""
        if text:
            self.home_guidance_text.setText(text)
            self.home_guidance.show()
        else:
            self.home_guidance.hide()
            self.home_guidance_text.clear()
        related = set(related_ids)
        for symptom_id, card in self._cards.items():
            card.set_related(symptom_id in related and symptom_id != self._selected_id)

    def clear_home_findings(self) -> None:
        self.show_home_findings("", [])

    def show_symptom_list(self, *, keep_context: bool = True) -> None:
        """Return to the symptom list without wiping case answers (unless keep_context=False)."""
        self._selected_id = ""
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("선택된 증상: 없음")
        self.start_btn.setEnabled(False)
        self.start_btn.setText("점검 시작")
        self.stack.setCurrentIndex(0)
        self.pre_err.hide()
        self.target_err.hide()
        if not keep_context:
            self.target_edit.clear()
            for g in (self.link_group, self.path_group, self.slow_scope_group):
                btn = g.checkedButton()
                if btn:
                    g.setExclusive(False)
                    btn.setChecked(False)
                    g.setExclusive(True)
            clear_diag_context()

    def open_precheck_for(self, symptom_id: str, *, restore_answers: bool = True) -> bool:
        """Show the pre-check subpage for a symptom (used by result '점검 정보 수정')."""
        if not symptom_id or not self._needs_precheck(symptom_id):
            return False
        self._selected_id = symptom_id
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        if symptom_id in self._cards:
            title = self._cards[symptom_id]._title.text()  # noqa: SLF001
            self.selection_lbl.setText(f"선택된 증상: {title}")
        self.start_btn.setEnabled(True)
        self.start_btn.setText("다음")
        self._open_precheck()
        if restore_answers:
            self._restore_answers_from_context()
        return True

    def _restore_answers_from_context(self) -> None:
        from app.diag_context import get_diag_context

        ctx = get_diag_context()
        path_map = {
            "client": self.radio_path_client,
            "browser": self.radio_path_browser,
            "both": self.radio_path_unk,
        }
        link_map = {
            "connected": self.radio_link_yes,
            "disconnected": self.radio_link_no,
            "unknown": self.radio_link_unk,
        }
        if ctx.access_path in path_map:
            path_map[ctx.access_path].setChecked(True)
        if ctx.vpn_link_answer in link_map:
            link_map[ctx.vpn_link_answer].setChecked(True)
        if ctx.internal_target:
            self.target_edit.setText(ctx.internal_target)
        else:
            self.target_edit.clear()
        slow_map = {
            SLOW_SCOPE_CONNECT: self.radio_slow_connect,
            SLOW_SCOPE_INTERNET: self.radio_slow_internet,
            SLOW_SCOPE_INTERNAL: self.radio_slow_internal,
            SLOW_SCOPE_UNKNOWN: self.radio_slow_unknown,
        }
        if ctx.slow_scope in slow_map:
            slow_map[ctx.slow_scope].setChecked(True)
        self._sync_target_block_for_symptom()
        self._sync_vpn_disconnect_gate()

    def _on_select(self, symptom_id: str) -> None:
        if symptom_id != self._selected_id:
            # Different symptom — do not carry prior answers into a new diagnosis
            clear_diag_context()
            self.target_edit.clear()
            for g in (self.link_group, self.path_group, self.slow_scope_group):
                btn = g.checkedButton()
                if btn:
                    g.setExclusive(False)
                    btn.setChecked(False)
                    g.setExclusive(True)
        self._selected_id = symptom_id
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        title = self._cards[symptom_id]._title.text()  # noqa: SLF001
        self.selection_lbl.setText(f"선택된 증상: {title}")
        self.start_btn.setEnabled(True)
        if self._needs_precheck(symptom_id):
            self.start_btn.setText("다음")
        else:
            self.start_btn.setText("점검 시작")

    def _on_primary(self) -> None:
        if not self._selected_id:
            return
        if self._needs_precheck(self._selected_id):
            self._open_precheck()
            return
        self.run_symptom.emit(self._selected_id)

    def _open_precheck(self) -> None:
        sym = self._symptom()
        if not sym:
            return
        self.pre_title.setText(sym.title)
        self.path_block.setVisible(bool(getattr(sym, "needs_access_path", False)))
        self.link_block.setVisible(bool(getattr(sym, "needs_vpn_link_question", False)))
        self.slow_scope_block.setVisible(bool(getattr(sym, "needs_slow_scope", False)))
        self._sync_target_block_for_symptom()
        self._sync_vpn_disconnect_gate()
        self.pre_err.hide()
        self.stack.setCurrentIndex(1)

    def _on_vpn_link_changed(self, _checked: bool = False) -> None:
        self._sync_vpn_disconnect_gate()

    def _on_slow_scope_changed(self, _checked: bool = False) -> None:
        self._sync_target_block_for_symptom()
        self._sync_vpn_disconnect_gate()

    def _vpn_disconnect_blocks_diagnosis(self) -> bool:
        """True when this precheck must not start diagnosis until VPN is connected."""
        if self._selected_id not in _VPN_PREMISED_UI:
            return False
        if not self.radio_link_no.isChecked():
            return False
        # VPN 연결 지연(connect_slow)은 미연결 상태에서도 진단 가능
        if self._selected_id == "slow" and self.radio_slow_connect.isChecked():
            return False
        return True

    def _sync_vpn_disconnect_gate(self) -> None:
        blocked = self._vpn_disconnect_blocks_diagnosis()
        self.disconnect_guide.setVisible(blocked)
        self.pre_connect_check.setVisible(blocked)
        if blocked:
            self.pre_start.setEnabled(False)
            self.target_block.setVisible(False)
            self.pre_err.hide()
            self.target_err.hide()
        else:
            self.pre_start.setEnabled(True)
            self._sync_target_block_for_symptom()

    def _sync_target_block_for_symptom(self) -> None:
        if self._vpn_disconnect_blocks_diagnosis():
            self.target_block.setVisible(False)
            return
        sym = self._symptom()
        if not sym:
            self.target_block.setVisible(False)
            return
        if getattr(sym, "needs_internal_target", False):
            self.target_prompt.setText("접속되지 않는 업무 시스템의 주소를 입력해 주세요.")
            self.target_hint.setText("주소를 모르면 입력하지 않고 진행해도 돼요.")
            self.target_edit.setPlaceholderText("예: https://portal.company.com 또는 10.0.0.20:443")
            self.target_block.setVisible(True)
            return
        if getattr(sym, "needs_slow_scope", False) and self.radio_slow_internal.isChecked():
            self.target_prompt.setText("속도가 느린 업무 시스템 주소 (선택)")
            self.target_hint.setText("주소를 입력하지 않아도 기본 점검을 진행할 수 있어요.")
            self.target_edit.setPlaceholderText("예: https://portal.company.com 또는 10.0.0.20:443")
            self.target_block.setVisible(True)
            return
        self.target_block.setVisible(False)

    def _back_to_list(self) -> None:
        # Keep symptom selection and radio answers
        self.stack.setCurrentIndex(0)

    def _require_radio(self, group: QButtonGroup, label: str) -> bool:
        if group.checkedButton() is None:
            self.pre_err.setText(f"{label}에 답해 주세요.")
            self.pre_err.show()
            return False
        return True

    def _on_pre_start(self) -> None:
        sym = self._symptom()
        if not sym:
            return
        self.pre_err.hide()
        self.target_err.hide()
        if self._vpn_disconnect_blocks_diagnosis():
            self.pre_err.setText(
                "VPN이 연결되지 않은 상태에서는 이 점검을 시작할 수 없어요. "
                "연결 후 다시 선택하거나 ‘VPN 연결 문제 검사하기’를 이용해 주세요."
            )
            self.pre_err.show()
            return

        if getattr(sym, "needs_access_path", False):
            if not self._require_radio(self.path_group, "접속 방법"):
                return
            if self.radio_path_browser.isChecked():
                set_access_path("browser")
            elif self.radio_path_client.isChecked():
                set_access_path("client")
            else:
                set_access_path("both")  # explicit "잘 모르겠어요"

        if getattr(sym, "needs_vpn_link_question", False):
            if not self._require_radio(self.link_group, "VPN 연결 상태"):
                return
            if self.radio_link_yes.isChecked():
                set_vpn_link_answer("connected")
            elif self.radio_link_no.isChecked():
                set_vpn_link_answer("disconnected")
            else:
                set_vpn_link_answer("unknown")

        if getattr(sym, "needs_slow_scope", False):
            if not self._require_radio(self.slow_scope_group, "속도 저하 상황"):
                return
            if self.radio_slow_connect.isChecked():
                set_slow_scope(SLOW_SCOPE_CONNECT)
            elif self.radio_slow_internet.isChecked():
                set_slow_scope(SLOW_SCOPE_INTERNET)
            elif self.radio_slow_internal.isChecked():
                set_slow_scope(SLOW_SCOPE_INTERNAL)
            else:
                set_slow_scope(SLOW_SCOPE_UNKNOWN)

        need_target = bool(getattr(sym, "needs_internal_target", False)) or (
            bool(getattr(sym, "needs_slow_scope", False)) and self.radio_slow_internal.isChecked()
        )
        if need_target:
            raw = self.target_edit.text().strip()
            if not raw:
                # Empty is allowed — basic diagnosis only, not an input error
                set_internal_target("", unknown=False)
            else:
                err = set_internal_target(raw, unknown=False)
                if err:
                    self.target_err.setText(err + " 주소를 수정하거나 비워 두고 진행해 주세요.")
                    self.target_err.show()
                    return
        else:
            set_internal_target("", unknown=False)

        self.run_symptom.emit(self._selected_id)
