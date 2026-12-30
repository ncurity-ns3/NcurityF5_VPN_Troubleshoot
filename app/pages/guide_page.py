"""In-app guidance for the Windows VPN troubleshooting flow."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from app import actions
from app.theme import BRAND_PRIMARY
from app.widgets import make_card, page_header, primary_button, secondary_button


_START = (
    ("홈에 확인할 항목이 있어요",
     "「발견된 문제 해결하기」를 누르세요. 기본 정보가 필요하면 입력한 뒤, 발견된 항목부터 자동으로 점검해요. "
     "이미 진행 중인 점검이 있으면 그 화면으로 이동해요."),
    ("홈은 정상인데 VPN이 안 돼요",
     "「문제 해결 시작」을 눌러 증상을 선택하세요. 홈의 정상 표시는 로그인이나 VPN 연결 성공까지 보장하지 않아요."),
    ("하던 점검을 계속하고 싶어요",
     "「이어서 진행하기」를 누르세요. 「새로 시작」을 선택하고 확인하면 진행 중인 입력과 결과가 초기화돼요."),
)

_HELP = (
    ("기본 정보와 증상은 어떻게 입력하나요?", (
        "VPN 로그인 ID 또는 사번, 회사에서 받은 VPN 접속 주소, 문제 발생 일시를 입력하세요. 시간이 불확실하면 「정확한 시간을 모르겠어요」를 선택하세요.",
        "오류 메시지나 기타 전달 사항에는 비밀번호, 인증번호, 로그인 링크를 넣지 마세요.",
        "설치·실행, 로그인·연결, VPN 사용 중, VPN 종료 후 중 문제가 생긴 시점을 고르세요. 증상이 모호하면 「어떤 문제인지 모르겠어요」로 시작할 수 있어요.",
        "증상을 고르고 「점검 시작」을 누르세요. 「다음」이 보이면 추가 질문에 먼저 답하세요.",
    )),
    ("점검 시작 버튼이 눌리지 않아요", (
        "증상을 선택했는지 확인하세요. 다른 분류를 누르면 이전 선택이 해제돼요.",
        "연결 후 인터넷, 사내 시스템, 속도 문제는 VPN이 연결된 상태에서 점검하세요. 연결 자체가 안 되면 「로그인·연결」에서 해당 증상을 고르세요.",
        "종료 후 인터넷 문제는 VPN 연결을 직접 종료한 뒤 현재 상태를 다시 선택하세요. 연결 여부를 모르겠다면 「잘 모르겠어요」를 선택하세요.",
        "연결 상태를 확인하지 못하거나 업무 시스템 주소를 비워 두면 일부 검사를 건너뛸 수 있어요.",
    )),
    ("점검 결과에 따라 무엇을 해야 하나요?", (
        "「확인 불가」나 점검하지 못한 항목이 있으면 입력 정보와 VPN 상태를 확인한 후 「다시 점검하기」를 누르세요.",
        "서버가 응답해도 로그인이나 VPN 연결은 실패할 수 있어요. 점검에서 문제가 발견되지 않아도 증상이 계속되면 기술지원 자료를 저장하세요.",
        "복구를 권하는 경우 작업 내용과 주의사항을 읽고 진행하세요. VPN이나 원격지원이 끊길 수 있으니 작업 중인 파일을 먼저 저장하세요.",
        "다시 설치할 때는 회사에서 받은 설치 파일을 사용하세요. 파일이 승인되지 않으면 기존 프로그램을 직접 삭제하지 말고 담당자에게 문의하세요.",
        "복구가 끝날 때까지 프로그램을 닫지 마세요. 재부팅 안내가 나오면 PC를 다시 시작한 뒤 VPN을 사용해 보세요. 같은 복구를 반복하지 마세요.",
    )),
    ("기술지원 자료는 어떻게 전달하나요?", (
        "점검 결과에서 「기술지원 자료 저장」을 누르세요. 두 원본 옵션은 담당자가 요청한 경우에만 선택하세요.",
        "기본 ZIP에도 로그인 ID, VPN 주소, Windows 사용자 이름, PC 이름, IP 주소와 네트워크 설정이 포함돼요. 원본 이벤트는 가려지지 않고 제조사 보고서에도 민감한 정보가 남을 수 있어요.",
        "「결과 폴더 열기」를 누르고 「진단 결과」에서 이번에 저장한 ZIP을 찾으세요. ‘일부 저장’이 표시됐다면 그 사실도 담당자에게 알려 주세요.",
        "회사에서 지정한 경로로 담당자에게만 전달하세요. 「기술지원 도구」는 담당자의 안내에 따라 사용하세요.",
    )),
)


def _text(value: str) -> QLabel:
    label = QLabel(value)
    label.setWordWrap(True)
    label.setStyleSheet("font-size: 13px; color: #475569;")
    return label


class GuidePage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        root.addWidget(page_header("이용 가이드", "홈 화면에서 내 상황에 맞는 버튼을 찾아보세요."))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        stack = QVBoxLayout(body)
        stack.setContentsMargins(0, 0, 6, 0)
        stack.setSpacing(10)
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)

        start = make_card()
        intro = QVBoxLayout(start)
        intro.setContentsMargins(18, 14, 18, 16)
        intro.setSpacing(5)
        for index, (situation, instruction) in enumerate(_START):
            if index:
                intro.addSpacing(8)
            title = QLabel(situation)
            title.setWordWrap(True)
            title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {BRAND_PRIMARY};")
            intro.addWidget(title)
            intro.addWidget(_text(instruction))
        stack.addWidget(start)
        stack.addSpacing(5)
        heading = QLabel("자주 묻는 질문")
        heading.setObjectName("cardTitle")
        stack.addWidget(heading)
        for question, lines in _HELP:
            stack.addWidget(self._section(question, lines))
        stack.addStretch()

        self.open_error = _text("")
        self.open_error.setStyleSheet("font-size: 13px; color: #B42318;")
        self.open_error.hide()
        root.addWidget(self.open_error)
        buttons = QHBoxLayout()
        self.folder = secondary_button("결과 폴더 열기")
        self.pdf = primary_button("이용 가이드 PDF 열기")
        self.folder.clicked.connect(lambda: self._open(actions.open_workdir, "결과 폴더"))
        self.pdf.clicked.connect(lambda: self._open(actions.open_guide_pdf, "이용 가이드 PDF"))
        buttons.addWidget(self.folder)
        buttons.addStretch()
        buttons.addWidget(self.pdf)
        root.addLayout(buttons)

    def _section(self, question: str, lines: tuple[str, ...]) -> QWidget:
        card = make_card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        toggle = QPushButton(question)
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle.setCheckable(True)
        toggle.setAccessibleName(question)
        toggle.setStyleSheet(
            "QPushButton { text-align: left; padding: 10px 13px; font-size: 13px; "
            "font-weight: bold; border: 1px solid transparent; }"
            "QPushButton:checked { background: #EDF5FF; color: #0655C0; }"
            "QPushButton:focus { border-color: #0260EA; }"
        )
        layout.addWidget(toggle)
        answer = QWidget()
        content = QVBoxLayout(answer)
        content.setContentsMargins(16, 12, 16, 14)
        content.setSpacing(8)
        for line in lines:
            content.addWidget(_text(line))
        layout.addWidget(answer)

        def expand(opened: bool) -> None:
            toggle.setText(("−   " if opened else "＋   ") + question)
            answer.setVisible(opened)

        toggle.toggled.connect(expand)
        expand(False)
        return card

    def _open(self, action, title: str) -> None:
        self.open_error.hide()
        try:
            result = action(lambda _message: None)
        except OSError:
            result = None
        if result is None or not result.ok:
            self.open_error.setText(f"{title} 열기에 실패했어요. 담당자에게 문의해 주세요.")
            self.open_error.show()
