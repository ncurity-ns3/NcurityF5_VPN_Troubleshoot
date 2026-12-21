"""Symptom selection — list + optional pre-check subpage (wizard step 2)."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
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
from app.line_icons import LineIcon
from app.user_symptoms import FULL_SCAN, get_symptom
from app.widgets import info_row, make_card, primary_button, secondary_button

# Display categories follow the VPN usage stages. Diagnosis ids stay unchanged.
UI_CATEGORIES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("install_exec", "설치·실행", "cube", ("install_update_fail", "not_running")),
    (
        "connect_auth",
        "로그인·연결",
        "login",
        ("login_page_fail", "auth_fail", "stuck_initializing", "browser_vpn"),
    ),
    (
        "in_use",
        "VPN 사용 중",
        "wifi",
        ("no_internet_after", "no_internal", "disconnect_reconnect", "slow"),
    ),
    ("after_disconnect", "VPN 종료 후", "power", ("post_disconnect_net",)),
)
ALWAYS_VISIBLE = ("other_error", "full_scan")
DISPLAY_HINTS = {
    "login_page_fail": "로그인 화면 자체가 나타나지 않아요.",
    "auth_fail": "아이디, 비밀번호 또는 OTP 인증이 실패해요.",
    "stuck_initializing": "VPN 연결이 더 이상 진행되지 않아요.",
    "browser_vpn": "VPN 연결을 시작할 수 없어요.",
}
DEFAULT_CATEGORY = "install_exec"

SYMPTOM_ICONS = {
    "install_update_fail": "download",
    "not_running": "play",
    "login_page_fail": "window",
    "auth_fail": "user",
    "stuck_initializing": "spinner",
    "browser_vpn": "link",
    "no_internet_after": "globe",
    "no_internal": "building",
    "disconnect_reconnect": "unlink",
    "slow": "gauge",
    "post_disconnect_net": "power",
    "other_error": "warning",
    "full_scan": "question",
}
SYMPTOM_CATEGORY = {
    symptom_id: category_id
    for category_id, _title, _icon, symptom_ids in UI_CATEGORIES
    for symptom_id in symptom_ids
}

# Symptoms that assume an active VPN before destination checks make sense.
# Matches diagnose._VPN_PREMISED_SYMPTOMS (engine gate stays separate).
_VPN_PREMISED_UI = frozenset({"no_internet_after", "no_internal", "slow"})


def _pass_clicks(widget: QWidget) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    widget.setStyleSheet((widget.styleSheet() + ";" if widget.styleSheet() else "") + "background: transparent;")


class _CategoryCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, category_id: str, title: str, icon: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.category_id = category_id
        self.setObjectName("categoryCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(76)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        self._icon = LineIcon(icon, 22, "#475569", self)
        layout.addWidget(self._icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        self._title = QLabel(title, self)
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _pass_clicks(self._title)
        layout.addWidget(self._title)
        self.set_selected(False)

    def set_selected(self, selected: bool) -> None:
        if selected:
            self.setStyleSheet(
                "QFrame#categoryCard { background: #EFF6FF; border: 1.5px solid #0260EA; border-radius: 10px; }"
            )
            self._title.setStyleSheet("background: transparent; font-size: 13px; font-weight: 700; color: #1A2332;")
            self._icon.set_color("#0260EA")
        else:
            self.setStyleSheet(
                "QFrame#categoryCard { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }"
                "QFrame#categoryCard:hover { border-color: #B8D4F0; background: #F8FBFF; }"
            )
            self._title.setStyleSheet("background: transparent; font-size: 13px; font-weight: 600; color: #1A2332;")
            self._icon.set_color("#475569")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.category_id)
        super().mouseReleaseEvent(event)


class _SymptomCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(
        self,
        symptom_id: str,
        title: str,
        hint: str,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self.symptom_id = symptom_id
        self.compact = compact
        self.setObjectName("symptomCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setMinimumHeight(46 if compact else 82)

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 8 if compact else 12, 16, 8 if compact else 12)
        row.setSpacing(10)
        self._icon = LineIcon(SYMPTOM_ICONS.get(symptom_id, "question"), 20, "#475569", self)
        row.addWidget(self._icon, alignment=Qt.AlignmentFlag.AlignVCenter)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        self._title = QLabel(title, self)
        self._title.setStyleSheet("background: transparent; font-size: 14px; font-weight: 600;")
        self._title.setWordWrap(True)
        _pass_clicks(self._title)
        left.addWidget(self._title)
        if hint and not compact:
            h_lbl = QLabel(hint, self)
            h_lbl.setObjectName("muted")
            h_lbl.setStyleSheet("background: transparent; font-size: 12px; color: #64748B;")
            h_lbl.setWordWrap(True)
            _pass_clicks(h_lbl)
            left.addWidget(h_lbl)
        row.addLayout(left, stretch=1)
        self._mark = QLabel("", self)
        self._mark.setFixedSize(18, 18)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _pass_clicks(self._mark)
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
                "QFrame#symptomCard { background: #FFFFFF; border: 1px dashed #0260EA; border-radius: 10px; }"
            )
            self._mark.setFixedWidth(32)
            self._mark.setText("관련")
            self._mark.setStyleSheet("background: transparent; color: #0260EA; font-size: 11px; font-weight: 700;")
            return
        if selected:
            self.setStyleSheet(
                "QFrame#symptomCard { border: 1.5px solid #0260EA; background: #EFF6FF; border-radius: 10px; }"
            )
            self._mark.setText("✓")
            self._mark.setStyleSheet(
                "background: #EFF6FF; color: #0260EA; border: 1.5px solid #0260EA; "
                "border-radius: 9px; font-size: 11px; font-weight: 700;"
            )
            self._icon.set_color("#0260EA")
        else:
            self.setStyleSheet(
                "QFrame#symptomCard { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }"
                "QFrame#symptomCard:hover { border-color: #B8D4F0; background: #F8FBFF; }"
            )
            self._mark.setText("")
            self._mark.setStyleSheet(
                "background: #FFFFFF; border: 1.5px solid #CBD5E1; border-radius: 9px;"
            )
            self._icon.set_color("#475569")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.symptom_id)
        super().mouseReleaseEvent(event)


class IssueHubPage(QWidget):
    run_symptom = pyqtSignal(str)
    back_requested = pyqtSignal()
    save_blank_hint = pyqtSignal()
    goto_connect_check = pyqtSignal()  # VPN 연결 문제 검사로 이동
    symptom_selected = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected_id = ""
        self._cards: dict[str, _SymptomCard] = {}
        self._category_cards: dict[str, _CategoryCard] = {}
        self._category_id = DEFAULT_CATEGORY
        self._answers: dict[str, str] = {}
        self._layout_mode = ""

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
        host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._list_host = host
        host.installEventFilter(self)
        layout = QVBoxLayout(host)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        title = QLabel("언제 문제가 발생하나요?")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(title)
        layout.addSpacing(10)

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

        self.category_host = QWidget()
        self.category_grid = QGridLayout(self.category_host)
        self.category_grid.setContentsMargins(0, 0, 0, 0)
        self.category_grid.setHorizontalSpacing(12)
        self.category_grid.setVerticalSpacing(12)
        for category_id, category_title, icon, _ids in UI_CATEGORIES:
            card = _CategoryCard(category_id, category_title, icon)
            card.clicked.connect(self.select_category)
            self._category_cards[category_id] = card
        layout.addWidget(self.category_host)
        layout.addSpacing(20)

        symptom_heading = QLabel("어떤 문제가 발생하나요?")
        symptom_heading.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(symptom_heading)
        layout.addSpacing(10)

        self.symptom_host = QWidget()
        self.symptom_grid = QGridLayout(self.symptom_host)
        self.symptom_grid.setContentsMargins(0, 0, 0, 0)
        self.symptom_grid.setHorizontalSpacing(12)
        self.symptom_grid.setVerticalSpacing(12)
        self.symptom_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.symptom_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        for _category_id, _title, _icon, symptom_ids in UI_CATEGORIES:
            for symptom_id in symptom_ids:
                sym = get_symptom(symptom_id)
                if sym is None:
                    continue
                card = _SymptomCard(sym.id, sym.title, DISPLAY_HINTS.get(sym.id, sym.hint), self.symptom_host)
                card.clicked.connect(self._on_select)
                self._cards[sym.id] = card
                card.hide()
        layout.addWidget(self.symptom_host)
        layout.addSpacing(12)

        self.extra_host = QWidget()
        self.extra_grid = QGridLayout(self.extra_host)
        self.extra_grid.setContentsMargins(0, 0, 0, 0)
        self.extra_grid.setHorizontalSpacing(12)
        self.extra_grid.setVerticalSpacing(12)
        other = get_symptom("other_error")
        if other is not None:
            other_card = _SymptomCard(other.id, other.title, other.hint, self.extra_host, compact=True)
            other_card.clicked.connect(self._on_select)
            self._cards[other.id] = other_card
        full_card = _SymptomCard(FULL_SCAN.id, FULL_SCAN.title, FULL_SCAN.hint, self.extra_host, compact=True)
        full_card.clicked.connect(self._on_select)
        self._cards[FULL_SCAN.id] = full_card
        layout.addWidget(self.extra_host)
        layout.addStretch(1)
        scroll.setWidget(host)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        outer.addWidget(scroll, stretch=1)

        footer = QFrame()
        footer.setObjectName("wizardFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(12)
        self.back_btn = secondary_button("이전")
        self.back_btn.setFixedHeight(36)
        self.back_btn.clicked.connect(self.back_requested.emit)
        row.addWidget(self.back_btn)
        row.addStretch(1)
        self.selection_lbl = QLabel("증상을 선택해 주세요.")
        self.selection_lbl.setObjectName("muted")
        self.selection_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.selection_lbl)
        self.start_btn = primary_button("점검 시작")
        self.start_btn.setFixedHeight(36)
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._on_primary)
        row.addWidget(self.start_btn)
        outer.addWidget(footer)
        self._apply_responsive_layout(force=True)
        return page

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is getattr(self, "_list_host", None) and event.type() == QEvent.Type.Resize:
            self._apply_responsive_layout()
        return super().eventFilter(watched, event)

    def _fit_precheck_scroll(self) -> None:
        body = getattr(self, "_pre_body_widget", None)
        scroll = getattr(self, "pre_scroll", None)
        if body is None or scroll is None:
            return
        layout = body.layout()
        needed = layout.sizeHint().height() if layout is not None else body.sizeHint().height()
        needed = max(needed, body.sizeHint().height(), body.minimumSizeHint().height())
        scroll.setMaximumHeight(16777215)
        available = max(120, self.stack.height() - 170)
        target = min(needed, available)
        if scroll.height() != target or scroll.minimumHeight() != target:
            scroll.setFixedHeight(target)

    def _category_symptom_ids(self) -> tuple[str, ...]:
        for category_id, _title, _icon, symptom_ids in UI_CATEGORIES:
            if category_id == self._category_id:
                return symptom_ids
        return ()

    def select_category(self, category_id: str, *, clear_symptom: bool = True) -> None:
        if category_id not in self._category_cards:
            return
        changed = category_id != self._category_id
        self._category_id = category_id
        if changed and clear_symptom:
            self._clear_symptom_choice()
        self._apply_responsive_layout(force=True)

    def _clear_symptom_choice(self) -> None:
        self._selected_id = ""
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("증상을 선택해 주세요.")
        self.start_btn.setEnabled(False)
        self.start_btn.setText("점검 시작")
        clear_diag_context()
        self.target_edit.clear()
        for group in (self.link_group, self.path_group, self.slow_scope_group):
            button = group.checkedButton()
            if button:
                group.setExclusive(False)
                button.setChecked(False)
                group.setExclusive(True)

    def _selection_is_available(self) -> bool:
        if not self._selected_id:
            return False
        if self._selected_id in ALWAYS_VISIBLE:
            return True
        return SYMPTOM_CATEGORY.get(self._selected_id) == self._category_id

    def selected_category_id(self) -> str:
        return self._category_id

    def visible_symptom_ids(self) -> list[str]:
        return [
            symptom_id
            for symptom_id, card in self._cards.items()
            if not card.isHidden()
        ]

    @staticmethod
    def _clear_grid(grid: QGridLayout) -> None:
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()

    def _apply_responsive_layout(self, *, force: bool = False) -> None:
        width = self._list_host.width()
        if width <= 0:
            width = self.width()
        if width >= 700:
            mode = "wide"
            category_columns = 4
            symptom_columns = 2
        elif width >= 560:
            mode = "medium"
            category_columns = 2
            symptom_columns = 2
        else:
            mode = "narrow"
            category_columns = 2
            symptom_columns = 1
        if not force and mode == self._layout_mode:
            return
        self._layout_mode = mode

        self._clear_grid(self.category_grid)
        for column in range(4):
            self.category_grid.setColumnStretch(column, 1 if column < category_columns else 0)
        for index, (category_id, _title, _icon, _ids) in enumerate(UI_CATEGORIES):
            card = self._category_cards[category_id]
            self.category_grid.addWidget(card, index // category_columns, index % category_columns)
            card.show()
            card.set_selected(category_id == self._category_id)

        self._clear_grid(self.symptom_grid)
        for column in range(2):
            self.symptom_grid.setColumnStretch(column, 1 if column < symptom_columns else 0)
        symptom_ids = self._category_symptom_ids()
        for index, symptom_id in enumerate(symptom_ids):
            card = self._cards.get(symptom_id)
            if card is None:
                continue
            if len(symptom_ids) == 1 and symptom_columns > 1:
                self.symptom_grid.addWidget(card, 0, 0, 1, symptom_columns, Qt.AlignmentFlag.AlignTop)
            else:
                self.symptom_grid.addWidget(
                    card, index // symptom_columns, index % symptom_columns, Qt.AlignmentFlag.AlignTop
                )
            card.show()
        self._clear_grid(self.extra_grid)
        extra_columns = 2 if symptom_columns == 2 else 1
        for column in range(2):
            self.extra_grid.setColumnStretch(column, 1 if column < extra_columns else 0)
        for index, symptom_id in enumerate(ALWAYS_VISIBLE):
            card = self._cards.get(symptom_id)
            if card is None:
                continue
            self.extra_grid.addWidget(card, index // extra_columns, index % extra_columns)
            card.show()

    # ----- precheck page -----
    def _build_precheck_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 4, 0, 0)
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
        self.pre_body.setContentsMargins(0, 8, 0, 8)
        self.pre_body.setSpacing(12)

        # Access path
        self.path_block = make_card()
        self.path_block.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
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
        self.link_block.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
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
        self.disconnect_guide.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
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
        self.slow_scope_block.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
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
        self.target_block.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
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
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        scroll.setMinimumHeight(0)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        outer.addWidget(scroll, stretch=1)

        footer = QFrame()
        footer.setObjectName("wizardFooter")
        br = QHBoxLayout(footer)
        br.setContentsMargins(12, 10, 12, 10)
        br.setSpacing(12)
        self.pre_back = secondary_button("이전")
        self.pre_back.setFixedHeight(36)
        self.pre_back.clicked.connect(self._back_to_list)
        br.addWidget(self.pre_back)
        br.addStretch(1)
        self.pre_connect_check = secondary_button("VPN 연결 문제 검사하기")
        self.pre_connect_check.setFixedHeight(36)
        self.pre_connect_check.clicked.connect(self.goto_connect_check.emit)
        self.pre_connect_check.hide()
        br.addWidget(self.pre_connect_check)
        self.pre_start = primary_button("점검 시작")
        self.pre_start.setFixedHeight(36)
        self.pre_start.clicked.connect(self._on_pre_start)
        br.addWidget(self.pre_start)
        outer.addWidget(footer)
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
        self._category_id = DEFAULT_CATEGORY
        self._apply_responsive_layout(force=True)
        for card in self._cards.values():
            card.set_selected(False)
        self.selection_lbl.setText("증상을 선택해 주세요.")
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
        self.selection_lbl.setText("증상을 선택해 주세요.")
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
        if symptom_id in SYMPTOM_CATEGORY:
            self.select_category(SYMPTOM_CATEGORY[symptom_id], clear_symptom=False)
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        if symptom_id in self._cards:
            title = self._cards[symptom_id]._title.text()  # noqa: SLF001
            self.selection_lbl.setText(title)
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
        if symptom_id in SYMPTOM_CATEGORY:
            self.select_category(SYMPTOM_CATEGORY[symptom_id], clear_symptom=False)
        for sid, card in self._cards.items():
            card.set_selected(sid == symptom_id)
        title = self._cards[symptom_id]._title.text()  # noqa: SLF001
        self.selection_lbl.setText(title)
        self.start_btn.setEnabled(True)
        if self._needs_precheck(symptom_id):
            self.start_btn.setText("다음")
        else:
            self.start_btn.setText("점검 시작")
        self.symptom_selected.emit(symptom_id)

    def _on_primary(self) -> None:
        if not self._selection_is_available():
            self._clear_symptom_choice()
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

    def _post_disconnect_connected_blocks(self) -> bool:
        return self._selected_id == "post_disconnect_net" and self.radio_link_yes.isChecked()

    def _vpn_disconnect_blocks_diagnosis(self) -> bool:
        """True when this precheck must not start diagnosis until VPN is connected."""
        if self._post_disconnect_connected_blocks():
            return True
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
        post_connected = self._post_disconnect_connected_blocks()
        if post_connected:
            self.disconnect_guide_title.setText("VPN 연결을 종료한 뒤 다시 점검해 주세요")
            self.disconnect_guide_body.setText(
                "이 문제는 VPN 연결을 종료한 상태에서 확인해요.\n"
                "VPN 프로그램에서 연결을 직접 종료한 뒤, 이 화면에서 연결 상태를 "
                "‘연결되어 있지 않아요’로 바꾼 다음 점검을 시작해 주세요.\n"
                "이 프로그램은 VPN 연결을 종료하지 않아요."
            )
        else:
            self.disconnect_guide_title.setText("VPN 연결 후 다시 점검해 주세요")
            self.disconnect_guide_body.setText(
                "이 문제는 VPN이 연결된 상태에서 확인해요.\n"
                "VPN에 연결한 뒤 이 화면에서 연결 상태를 ‘연결되어 있어요’로 바꾼 다음 "
                "점검을 시작해 주세요.\n"
                "연결 자체가 안 되면 아래 버튼으로 연결 문제를 점검할 수 있어요."
            )
        self.disconnect_guide.setVisible(blocked)
        self.pre_connect_check.setVisible(blocked and not post_connected)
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
            if self._post_disconnect_connected_blocks():
                self.pre_err.setText(
                    "VPN이 연결된 상태에서는 종료 후 인터넷 문제를 점검할 수 없어요. "
                    "VPN 프로그램에서 연결을 종료한 뒤 다시 선택해 주세요."
                )
            else:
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
