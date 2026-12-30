"""User information — wizard step 1 for VPN troubleshooting."""

from __future__ import annotations

from PyQt6.QtCore import QDateTime, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDateTimeEdit,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.form_controls import (
    CHECKBOX_QSS,
    SINGLE_LINE_EDIT_QSS,
    StyledComboBox,
    StyledDateTimePicker,
)
from app.user_info import (
    ISSUE_TIME_UNKNOWN,
    ISSUE_TIME_UNKNOWN_LABEL,
    UserCaseInfo,
    mark_session_case_confirmed,
    save_user_info,
    validate_issue_time,
    validate_vpn_domain,
)
from app.widgets import primary_button, secondary_button

_NETWORK_ENV_PLACEHOLDER = "인터넷 연결 환경을 선택해 주세요"
_NETWORK_ENV_OPTIONS = (
    "집 (가정용 인터넷)",
    "회사 (Wi-Fi / 유선)",
    "모바일 핫스팟",
    "외부 공용 Wi-Fi",
    "잘 모르겠어요",
)


class UserInfoPage(QWidget):
    saved = pyqtSignal(object)
    continue_flow = pyqtSignal(object)
    back_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setSpacing(12)

        self.sub_lbl = QLabel("아래 정보를 입력해 주세요. * 표시된 항목은 꼭 입력해 주세요.")
        self.sub_lbl.setObjectName("pageSubtitle")
        self.sub_lbl.setWordWrap(True)
        layout.addWidget(self.sub_lbl)

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setSpacing(10)
        form.setContentsMargins(20, 18, 20, 18)

        # 1. VPN 로그인 ID
        self.user_id = QLineEdit()
        self.user_id.setStyleSheet(SINGLE_LINE_EDIT_QSS)
        self.user_id.setPlaceholderText("예: hong.gildong 또는 2024001")
        form.addRow("VPN 로그인 ID / 사번 *", self.user_id)
        self.err_user_id = QLabel("")
        self.err_user_id.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_user_id.setWordWrap(True)
        self.err_user_id.hide()
        form.addRow("", self.err_user_id)

        # 2. VPN 접속 주소
        self.vpn_domain = QLineEdit()
        self.vpn_domain.setStyleSheet(SINGLE_LINE_EDIT_QSS)
        self.vpn_domain.setPlaceholderText("예: vpn.company.co.kr 또는 203.0.113.10")
        form.addRow("VPN 접속 주소 *", self.vpn_domain)
        self.err_vpn = QLabel("")
        self.err_vpn.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_vpn.setWordWrap(True)
        self.err_vpn.hide()
        form.addRow("", self.err_vpn)

        # 3. 문제 발생 일시 — 통합 Wheel Picker
        time_row = QWidget()
        time_lay = QHBoxLayout(time_row)
        time_lay.setContentsMargins(0, 0, 0, 0)
        time_lay.setSpacing(10)

        self.issue_datetime = StyledDateTimePicker()
        self.issue_datetime.setDateTime(QDateTime.currentDateTime())
        # Compatibility aliases used by existing tests / callers
        self.issue_date = self.issue_datetime
        self.issue_time = self.issue_datetime

        self.issue_time_edit = QDateTimeEdit()
        self.issue_time_edit.setCalendarPopup(True)
        self.issue_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.issue_time_edit.setDateTime(QDateTime.currentDateTime())
        self.issue_time_edit.hide()

        time_lay.addWidget(self.issue_datetime)
        self.unknown_time_chk = QCheckBox(ISSUE_TIME_UNKNOWN_LABEL)
        self.unknown_time_chk.setStyleSheet(CHECKBOX_QSS)
        self.unknown_time_chk.toggled.connect(self._on_unknown_toggled)
        time_lay.addWidget(self.unknown_time_chk)
        time_lay.addStretch(1)
        form.addRow("문제 발생 일시 *", time_row)
        time_hint = QLabel(
            "처음에는 현재 시각이 들어가 있어요. 실제로 문제가 생긴 시각으로 바꾸거나 "
            f"'{ISSUE_TIME_UNKNOWN_LABEL}'를 선택해 주세요."
        )
        time_hint.setObjectName("muted")
        time_hint.setWordWrap(True)
        form.addRow("", time_hint)
        self.err_time = QLabel("")
        self.err_time.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_time.setWordWrap(True)
        self.err_time.hide()
        form.addRow("", self.err_time)

        # 4. 인터넷 연결 환경 (선택 — placeholder only, not a list item)
        self.network_env = StyledComboBox()
        for opt in _NETWORK_ENV_OPTIONS:
            self.network_env.addItem(opt, opt)
        self.network_env.set_placeholder(_NETWORK_ENV_PLACEHOLDER)
        self.network_env.setCurrentIndex(-1)
        form.addRow("인터넷 연결 환경 (선택)", self.network_env)

        # 5. 기타 전달 사항
        self.extra_note = QLineEdit()
        self.extra_note.setStyleSheet(SINGLE_LINE_EDIT_QSS)
        self.extra_note.setPlaceholderText("담당자에게 전달할 기타 사항 (선택)")
        form.addRow("기타 전달 사항 (선택)", self.extra_note)

        # 6. 오류 메시지
        self.error_text = QTextEdit()
        self.error_text.setPlaceholderText("화면에 표시된 오류 메시지나 코드를 붙여 넣어 주세요 (선택)")
        self.error_text.setFixedHeight(80)
        form.addRow("오류 메시지 (선택)", self.error_text)

        layout.addWidget(card)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #6B7280;")
        layout.addWidget(self.status_lbl)
        layout.addStretch(1)

        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        outer.addWidget(scroll, stretch=1)

        footer = QFrame()
        footer.setObjectName("wizardFooter")
        btn_row = QHBoxLayout(footer)
        btn_row.setContentsMargins(12, 10, 12, 10)
        btn_row.setSpacing(12)
        self.back_btn = secondary_button("이전")
        self.back_btn.setFixedHeight(36)
        self.back_btn.clicked.connect(self.back_requested.emit)
        btn_row.addWidget(self.back_btn)
        btn_row.addStretch(1)
        self.save_btn = primary_button("다음")
        self.save_btn.setFixedHeight(36)
        self.save_btn.clicked.connect(self._on_next)
        btn_row.addWidget(self.save_btn)
        outer.addWidget(footer)

        self.prepare_for_new_case()

    def showEvent(self, event) -> None:  # noqa: N802
        if self.status_lbl.text() == "정보를 저장했어요. 다음 단계로 이동해요.":
            self.status_lbl.setText("")
        super().showEvent(event)

    def _sync_combined_datetime(self) -> QDateTime:
        dt = self.issue_datetime.dateTime()
        self.issue_time_edit.setDateTime(dt)
        return dt

    def _on_unknown_toggled(self, checked: bool) -> None:
        self.issue_datetime.setEnabled(not checked)
        self.issue_time_edit.setEnabled(not checked)

    def _clear_field_errors(self) -> None:
        for w in (self.err_user_id, self.err_time, self.err_vpn):
            w.hide()
            w.setText("")

    def prepare_for_new_case(self) -> None:
        """Always blank required fields for a new solve session (no auto-reuse)."""
        self._clear_field_errors()
        self.user_id.clear()
        self.vpn_domain.clear()
        now = QDateTime.currentDateTime()
        self.issue_datetime.setDateTime(now)
        self.issue_time_edit.setDateTime(now)
        self.unknown_time_chk.setChecked(False)
        self.issue_datetime.setEnabled(True)
        self.issue_time_edit.setEnabled(True)
        self.network_env.setCurrentIndex(-1)
        self.network_env.setPlaceholderText(_NETWORK_ENV_PLACEHOLDER)
        self.extra_note.clear()
        self.error_text.clear()
        self.status_lbl.setText("")
        self.sub_lbl.setText("아래 정보를 입력해 주세요. * 표시된 항목은 꼭 입력해 주세요.")

    def _selected_network_env(self) -> str:
        data = self.network_env.currentData()
        if data is None:
            return ""
        return str(data).strip()

    def _on_next(self) -> None:
        self._clear_field_errors()
        unknown_t = self.unknown_time_chk.isChecked()
        dt = self._sync_combined_datetime()
        issue_time_str = (
            ISSUE_TIME_UNKNOWN if unknown_t else dt.toString("yyyy-MM-dd HH:mm")
        )
        info = UserCaseInfo(
            user_id=self.user_id.text().strip(),
            issue_time=issue_time_str,
            vpn_domain=self.vpn_domain.text().strip(),
            extra_note=self.extra_note.text().strip(),
            error_text=self.error_text.toPlainText().strip(),
            network_env=self._selected_network_env(),
            issue_time_unknown=unknown_t,
        )

        has_err = False
        if not info.user_id:
            self.err_user_id.setText("VPN 로그인 ID 또는 사번을 입력해 주세요.")
            self.err_user_id.show()
            has_err = True
        ok_d, msg_d = validate_vpn_domain(info.vpn_domain)
        if not ok_d:
            self.err_vpn.setText(msg_d + " 예: vpn.company.co.kr")
            self.err_vpn.show()
            has_err = True
        if not unknown_t:
            ok_t, msg_t = validate_issue_time(info.issue_time)
            if not ok_t:
                self.err_time.setText(msg_t + f" 모르면 '{ISSUE_TIME_UNKNOWN_LABEL}'를 선택하세요.")
                self.err_time.show()
                has_err = True

        if has_err:
            self.status_lbl.setStyleSheet("color: #DC2626;")
            self.status_lbl.setText("빨간 안내가 표시된 항목을 수정한 뒤 다시 시도해 주세요.")
            self.saved.emit(info)
            return

        _jp, tp = save_user_info(info)
        mark_session_case_confirmed()
        self.status_lbl.setStyleSheet("color: #059669;")
        self.status_lbl.setText("정보를 저장했어요. 다음 단계로 이동해요.")
        self.saved.emit(info)
        self.continue_flow.emit(info)

    def set_flow_mode(self, mode: str) -> None:
        if mode == "troubleshoot":
            self.prepare_for_new_case()
        self.back_btn.show()
        self.save_btn.setText("다음")
