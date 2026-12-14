"""User information — wizard step 1 for VPN troubleshooting."""

from __future__ import annotations

from PyQt6.QtCore import QDateTime, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.user_info import (
    ISSUE_TIME_UNKNOWN,
    UserCaseInfo,
    get_user_info,
    save_user_info,
    validate_issue_time,
    validate_vpn_domain,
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
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4, 4, 12, 8)
        layout.setSpacing(12)

        self.sub_lbl = QLabel(
            "진단에 필요한 기본 정보를 확인합니다. 필수 항목(*)을 입력한 뒤 다음으로 진행하세요."
        )
        self.sub_lbl.setObjectName("PageSubtitle")
        self.sub_lbl.setWordWrap(True)
        layout.addWidget(self.sub_lbl)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setSpacing(10)
        form.setContentsMargins(16, 16, 16, 16)

        self.user_id = QLineEdit()
        self.user_id.setPlaceholderText("예: hong.gildong 또는 2024001")
        form.addRow("사용자 ID / 사번 *", self.user_id)
        self.err_user_id = QLabel("")
        self.err_user_id.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_user_id.setWordWrap(True)
        self.err_user_id.hide()
        form.addRow("", self.err_user_id)

        time_row = QWidget()
        time_lay = QHBoxLayout(time_row)
        time_lay.setContentsMargins(0, 0, 0, 0)
        time_lay.setSpacing(10)
        self.issue_time_edit = QDateTimeEdit()
        self.issue_time_edit.setCalendarPopup(True)
        self.issue_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.issue_time_edit.setDateTime(QDateTime.currentDateTime())
        time_lay.addWidget(self.issue_time_edit, 1)
        self.unknown_time_chk = QCheckBox(ISSUE_TIME_UNKNOWN)
        self.unknown_time_chk.toggled.connect(self._on_unknown_toggled)
        time_lay.addWidget(self.unknown_time_chk)
        form.addRow("문제 발생 시각 *", time_row)
        self.err_time = QLabel("")
        self.err_time.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_time.setWordWrap(True)
        self.err_time.hide()
        form.addRow("", self.err_time)

        self.vpn_domain = QLineEdit()
        self.vpn_domain.setPlaceholderText("예: vpn.company.co.kr 또는 203.0.113.10")
        form.addRow("VPN 접속 도메인/IP *", self.vpn_domain)
        self.err_vpn = QLabel("")
        self.err_vpn.setStyleSheet("color: #DC2626; font-size: 12px;")
        self.err_vpn.setWordWrap(True)
        self.err_vpn.hide()
        form.addRow("", self.err_vpn)

        self.network_env = QComboBox()
        self.network_env.addItems(
            ["", "재택(가정용 인터넷)", "사내(Wi-Fi/유선)", "모바일 테더링", "외부 공용망", "기타"]
        )
        form.addRow("네트워크 환경 (선택)", self.network_env)

        self.extra_note = QLineEdit()
        self.extra_note.setPlaceholderText("추가로 전달할 설명이 있으면 입력하세요 (선택)")
        form.addRow("추가 설명 (선택)", self.extra_note)

        self.error_text = QTextEdit()
        self.error_text.setPlaceholderText("화면에 표시된 오류 메시지나 코드를 붙여 넣어 주세요 (선택)")
        self.error_text.setFixedHeight(80)
        form.addRow("오류 메시지 (선택)", self.error_text)

        layout.addWidget(card)

        hint = QLabel("선택한 증상은 다음 단계에서 지정되며 진단 정보에 자동으로 반영됩니다.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        btn_row = QHBoxLayout()
        self.back_btn = QPushButton("이전")
        self.back_btn.clicked.connect(self.back_requested.emit)
        btn_row.addWidget(self.back_btn)
        btn_row.addStretch(1)
        self.save_btn = QPushButton("다음: 증상 선택")
        self.save_btn.setObjectName("PrimaryBtn")
        self.save_btn.clicked.connect(self._on_next)
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #6B7280;")
        layout.addWidget(self.status_lbl)
        layout.addStretch(1)

        self.prepare_for_new_case()

    def _on_unknown_toggled(self, checked: bool) -> None:
        self.issue_time_edit.setEnabled(not checked)

    def _clear_field_errors(self) -> None:
        for w in (self.err_user_id, self.err_time, self.err_vpn):
            w.hide()
            w.setText("")

    def prepare_for_new_case(self) -> None:
        """Reuse saved ID/domain; clear per-incident fields for a new diagnosis."""
        self._clear_field_errors()
        saved = get_user_info()
        self.user_id.setText(saved.user_id.strip())
        self.vpn_domain.setText(saved.vpn_domain.strip())
        # Per-incident fields always start fresh
        self.issue_time_edit.setDateTime(QDateTime.currentDateTime())
        self.unknown_time_chk.setChecked(False)
        self.issue_time_edit.setEnabled(True)
        self.network_env.setCurrentIndex(0)
        self.extra_note.clear()
        self.error_text.clear()
        self.status_lbl.setText("")
        if saved.user_id.strip() or saved.vpn_domain.strip():
            self.sub_lbl.setText(
                "이전에 저장한 사용자 ID·VPN 주소를 불러왔습니다. "
                "이번 문제의 발생 시각을 확인한 뒤 다음으로 진행하세요."
            )
        else:
            self.sub_lbl.setText(
                "진단에 필요한 기본 정보를 입력합니다. 필수 항목(*)을 입력한 뒤 다음으로 진행하세요."
            )

    def _on_next(self) -> None:
        self._clear_field_errors()
        unknown_t = self.unknown_time_chk.isChecked()
        issue_time_str = (
            ISSUE_TIME_UNKNOWN
            if unknown_t
            else self.issue_time_edit.dateTime().toString("yyyy-MM-dd HH:mm")
        )
        info = UserCaseInfo(
            user_id=self.user_id.text().strip(),
            issue_time=issue_time_str,
            vpn_domain=self.vpn_domain.text().strip(),
            symptom=self.extra_note.text().strip(),
            error_text=self.error_text.toPlainText().strip(),
            network_env=self.network_env.currentText().strip(),
            issue_time_unknown=unknown_t,
        )

        has_err = False
        if not info.user_id:
            self.err_user_id.setText("사용자 ID 또는 사번을 입력해 주세요.")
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
                self.err_time.setText(msg_t + " 모르면 '발생 시각 모름'을 선택하세요.")
                self.err_time.show()
                has_err = True

        if has_err:
            self.status_lbl.setStyleSheet("color: #DC2626;")
            self.status_lbl.setText("빨간 안내가 표시된 항목을 수정한 뒤 다시 시도해 주세요.")
            self.saved.emit(info)
            return

        _jp, tp = save_user_info(info)
        self.status_lbl.setStyleSheet("color: #059669;")
        self.status_lbl.setText(f"저장 완료 — 다음 단계에서 증상을 선택하세요. ({tp.name})")
        self.saved.emit(info)
        self.continue_flow.emit(info)

    # Compatibility aliases used by older callers
    def set_flow_mode(self, mode: str) -> None:
        if mode == "troubleshoot":
            self.prepare_for_new_case()
        self.back_btn.show()
        self.save_btn.setText("다음: 증상 선택")
