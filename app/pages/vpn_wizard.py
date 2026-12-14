"""VPN troubleshooting wizard — info → symptom → diagnosis → resolution."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.pages.issue_hub import IssueHubPage
from app.pages.user_info_page import UserInfoPage
from app.pages.user_result import UserProgressPage, UserResultPage
from app.user_info import clear_session_case_confirmed
from app.widgets import page_header


class WizardStepBar(QWidget):
    STEPS = ("정보 입력", "증상 선택", "자동 진단", "문제 해결")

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

        root.addWidget(
            page_header(
                "VPN 문제 해결",
                "안내에 따라 정보를 입력하고 증상을 선택한 뒤 자동 진단을 진행합니다.",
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
        self.show_step(self.STEP_INFO)

    @property
    def current_step(self) -> int:
        return self._step

    def show_step(self, step: int) -> None:
        self._step = max(0, min(step, self.STEP_FIX))
        self.stack.setCurrentIndex(self._step)
        self.step_bar.set_step(self._step)

    def begin_new_session(self) -> None:
        """Always start at info entry with blank fields (no auto-reuse of prior case)."""
        clear_session_case_confirmed()
        self.info_page.prepare_for_new_case()
        self.symptom_page.clear_selection()
        self.result_page.hide_post_recovery_outcome()
        self.show_step(self.STEP_INFO)

    def go_symptoms(self) -> None:
        self.show_step(self.STEP_SYMPTOM)

    def go_diagnosis(self) -> None:
        self.show_step(self.STEP_DIAG)

    def go_resolution(self) -> None:
        self.show_step(self.STEP_FIX)
