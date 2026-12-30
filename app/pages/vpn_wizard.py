"""VPN troubleshooting wizard — info → symptom → diagnosis → resolution."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.pages.issue_hub import IssueHubPage
from app.pages.user_info_page import UserInfoPage
from app.pages.user_result import UserProgressPage, UserResultPage
from app.diag_context import clear_diag_context
from app.user_info import clear_session_case_confirmed, get_user_info, is_session_case_confirmed
from app.user_symptoms import FULL_SCAN, get_symptom
from app.widgets import page_header


class WizardStepBar(QWidget):
    STEPS = ("기본 정보", "증상 선택", "자동 점검", "문제 해결")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        wrap = QFrame()
        wrap.setObjectName("wizardStepBar")
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        self._labels: list[QLabel] = []
        self._dots: list[QLabel] = []
        for i, name in enumerate(self.STEPS):
            if i:
                sep = QLabel("—")
                sep.setObjectName("muted")
                lay.addWidget(sep)
            cell = QHBoxLayout()
            cell.setSpacing(6)
            dot = QLabel(str(i + 1))
            dot.setFixedSize(22, 22)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._dots.append(dot)
            cell.addWidget(dot)
            lbl = QLabel(name)
            self._labels.append(lbl)
            cell.addWidget(lbl)
            lay.addLayout(cell)
        lay.addStretch(1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 4)
        outer.setSpacing(0)
        outer.addWidget(wrap)
        self.set_step(0)

    def set_step(self, index: int) -> None:
        for i, (lbl, dot) in enumerate(zip(self._labels, self._dots)):
            if i == index:
                lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #0260EA;")
                dot.setStyleSheet(
                    "background: #0260EA; color: #FFFFFF; border-radius: 11px; "
                    "font-size: 11px; font-weight: 700;"
                )
            elif i < index:
                lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #1A7F37;")
                dot.setStyleSheet(
                    "background: #ECFDF3; color: #1A7F37; border: 1px solid #A7F3D0; "
                    "border-radius: 11px; font-size: 11px; font-weight: 700;"
                )
            else:
                lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #64748B;")
                dot.setStyleSheet(
                    "background: #F1F5F9; color: #64748B; border: 1px solid #E2E8F0; "
                    "border-radius: 11px; font-size: 11px; font-weight: 600;"
                )
            dot.show()


class VpnWizardPage(QWidget):
    """Hosts the 4-step VPN problem-solving flow."""

    STEP_INFO = 0
    STEP_SYMPTOM = 1
    STEP_DIAG = 2
    STEP_FIX = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(10)
        self.setObjectName("wizardPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        root.addWidget(
            page_header(
                "VPN 문제 해결",
                "정보를 입력하고 증상을 선택하면 문제를 자동으로 점검해요.",
            )
        )
        self.step_bar = WizardStepBar()
        root.addWidget(self.step_bar)

        self.stack = QStackedWidget()
        self.info_page = UserInfoPage()
        self.symptom_page = IssueHubPage()
        self.progress_page = UserProgressPage()
        self.result_page = UserResultPage()
        for w in (
            self.info_page,
            self.symptom_page,
            self.progress_page,
            self.result_page,
        ):
            self.stack.addWidget(w)
        root.addWidget(self.stack, stretch=1)

        self._step = self.STEP_INFO
        self._session_active = False
        self.show_step(self.STEP_INFO)

    @property
    def current_step(self) -> int:
        return self._step

    def has_active_session(self) -> bool:
        return self._session_active

    def show_step(self, step: int) -> None:
        self._step = max(0, min(step, self.STEP_FIX))
        self.stack.setCurrentIndex(self._step)
        self.step_bar.set_step(self._step)

    def begin_new_session(self) -> None:
        """Explicit new diagnosis — blank fields; never reuse prior case or disk autofill."""
        clear_session_case_confirmed()
        clear_diag_context()
        self.info_page.prepare_for_new_case()
        self.symptom_page.clear_selection()
        self.symptom_page.clear_home_findings()
        self.result_page.reset_for_new_session()
        self.show_step(self.STEP_INFO)
        self._session_active = True

    def mark_session_active(self) -> None:
        self._session_active = True

    def step_summary(self) -> str:
        """Short progress text for the home CTA when a session is in progress."""
        step_names = WizardStepBar.STEPS
        step_label = step_names[self._step] if 0 <= self._step < len(step_names) else "진행 중"
        info_done = is_session_case_confirmed() and get_user_info().is_complete()
        sid = self.symptom_page.selected_symptom_id()
        if self._step == self.STEP_INFO:
            return "기본 정보 입력 단계"
        if self._step == self.STEP_SYMPTOM:
            if info_done:
                return "사용자 정보 입력 완료 · 증상 선택 단계"
            return "증상 선택 단계"
        if self._step == self.STEP_DIAG:
            return "자동 점검 진행 중"
        # STEP_FIX
        if sid:
            sym = FULL_SCAN if sid == FULL_SCAN.id else get_symptom(sid)
            title = sym.title if sym else sid
            return f"점검 결과 확인 · {title}"
        return f"{step_label} 단계"

    def go_symptoms(self) -> None:
        self._session_active = True
        self.show_step(self.STEP_SYMPTOM)

    def go_diagnosis(self) -> None:
        self._session_active = True
        self.show_step(self.STEP_DIAG)

    def go_resolution(self) -> None:
        self._session_active = True
        self.show_step(self.STEP_FIX)
