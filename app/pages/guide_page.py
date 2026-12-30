"""In-app guidance for the Windows VPN troubleshooting flow."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from app import actions
from app.line_icons import LineIcon
from app.widgets import page_header, primary_button, secondary_button


_START = (
    ("warning", "홈에 확인할 항목이 있어요", "발견된 문제 해결하기",
     "기본 정보 입력 후 발견된 항목을 자동 점검해요. 진행 중인 점검이 있으면 해당 화면으로 이동해요."),
    ("unlink", "홈은 정상인데 VPN이 안 돼요", "문제 해결 시작",
     "홈에서 정상으로 표시돼도 로그인이나 VPN 연결은 실패할 수 있어요."),
    ("play", "하던 점검을 계속하고 싶어요", "이어서 진행하기",
     "‘새로 시작’을 누르고 확인하면 입력 정보와 점검 결과가 지워져요."),
)

_HELP = (
    ("기본 정보와 증상은 어떻게 입력하나요?", (
        ("기본 정보", "VPN 로그인 ID 또는 사번과 회사에서 받은 VPN 접속 주소를 입력하세요."),
        ("발생 일시", "문제가 생긴 날짜와 시간을 입력하세요. 기억나지 않으면 ‘정확한 시간을 모르겠어요’를 선택하세요."),
        ("증상 선택", "문제가 생긴 단계와 증상을 고르세요. 확실하지 않으면 ‘어떤 문제인지 모르겠어요’를 선택하세요."),
        ("점검 시작", "‘다음’이 보이면 추가 질문에 답한 후 ‘점검 시작’을 누르세요."),
    ), "오류 메시지와 기타 전달 사항에 비밀번호, 인증번호, 로그인 링크를 입력하지 마세요."),
    ("점검 시작 버튼이 눌리지 않아요", (
        ("증상 선택", "분류를 바꾸면 이전 선택이 해제돼요. 증상을 다시 고르세요."),
        ("연결 실패", "VPN에 연결할 수 없다면 ‘로그인·연결’에서 해당 증상을 고르세요."),
        ("연결 지연", "속도 문제에서 ‘VPN에 연결하는 데 오래 걸려요’를 고르세요. VPN에 연결하기 전에도 점검할 수 있어요."),
        ("VPN 사용 중", "인터넷이나 사내 시스템 접속이 안 되거나 속도가 느리면 VPN 연결을 유지한 채 점검하세요."),
        ("종료 후", "VPN 연결을 직접 끊은 뒤 현재 상태를 다시 고르세요. 연결 여부가 불확실하면 ‘잘 모르겠어요’를 선택하세요."),
    ), "연결 상태를 확인할 수 없거나 업무 시스템 주소를 생략하면 일부 검사를 건너뛸 수 있어요."),
    ("점검 결과에 따라 무엇을 해야 하나요?", (
        ("확인 불가", "‘확인 불가’나 ‘미검사’ 항목이 있으면 입력 정보와 VPN 상태를 확인하고 ‘다시 점검하기’를 누르세요."),
        ("문제 미발견", "서버가 응답해도 로그인이나 VPN 연결은 실패할 수 있어요. 증상이 계속되면 기술지원 자료를 저장하세요."),
        ("복구 권장", "VPN이나 원격지원이 끊길 수 있어요. 작업 중인 파일을 저장하고 복구 내용과 주의사항을 확인하세요."),
        ("재설치", "회사에서 받은 설치 파일이 승인되지 않으면 기존 프로그램을 삭제하지 말고 담당자에게 문의하세요."),
        ("복구 완료", "재부팅 안내가 나오면 PC를 다시 시작하세요. 증상이 계속되면 복구를 반복하지 말고 담당자에게 문의하세요."),
    ), "복구가 끝날 때까지 프로그램을 닫지 마세요."),
    ("기술지원 자료는 어떻게 전달하나요?", (
        ("자료 저장", "점검 결과에서 ‘기술지원 자료 저장’을 누르세요. 원본 두 항목은 담당자가 요청할 때만 선택하세요."),
        ("파일 찾기", "‘결과 폴더 열기’를 누르고 ‘진단 결과’에서 이번에 저장한 ZIP을 찾으세요."),
        ("저장 상태", "‘일부 저장’이면 담당자에게 알리세요. ‘저장 확인 필요’라면 폴더 전체를 보내지 말고 필요한 파일을 문의하세요."),
        ("전달 방법", "회사가 지정한 경로로 담당자에게만 전달하세요. ‘기술지원 도구’는 담당자의 안내에 따라 사용하세요."),
    ), "기본 ZIP에도 로그인 ID, VPN 주소, Windows 사용자 이름, PC 이름, IP 주소와 네트워크 설정이 포함돼요. 원본 이벤트는 가려지지 않으며 제조사 보고서에도 민감한 정보가 남을 수 있어요."),
)


def _text(value: str, style: str = "", *, wrap: bool = True) -> QLabel:
    label = QLabel(value)
    label.setWordWrap(wrap)
    label.setStyleSheet("font-size: 14px; color: #384B62; background: transparent;" + style)
    return label


def _panel() -> QFrame:
    frame = QFrame()
    frame.setObjectName("guidePanel")
    frame.setStyleSheet(
        "QFrame#guidePanel { background: white; border: 1px solid #DFE6F0; border-radius: 12px; }"
    )
    return frame


def _line() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet("background: #E6EBF2; border: none;")
    return line


def _start_table() -> QFrame:
    # This is a reference to the Home buttons, not a second set of actions.
    card = _panel()
    grid = QGridLayout(card)
    grid.setContentsMargins(18, 12, 18, 14)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(10)
    grid.setColumnStretch(1, 1)
    caption = "color: #52667F; font-size: 13px; font-weight: 600;"
    grid.addWidget(_text("내 상황", caption), 0, 0, 1, 2)
    grid.addWidget(_text("홈에서 누를 버튼", caption, wrap=False), 0, 2)
    for i, (icon, title, action, detail) in enumerate(_START):
        row = i * 2 + 2
        grid.addWidget(_line(), row - 1, 0, 1, 3)
        tile = QFrame()
        tile.setObjectName("guideIcon")
        tile.setFixedSize(34, 34)
        tile.setStyleSheet("QFrame#guideIcon { background: #EBF3FF; border-radius: 10px; }")
        glyph = LineIcon(icon, 20, "#155BC4", tile)
        glyph.move(7, 7)
        grid.addWidget(tile, row, 0)
        group = QVBoxLayout()
        group.setSpacing(3)
        group.addWidget(_text(title, "font-size: 15px; font-weight: 700; color: #16263B;"))
        group.addWidget(_text(detail, "color: #51637B;"))
        grid.addLayout(group, row, 1)
        grid.addWidget(_text(action, "color: #1057BC; font-weight: 700;", wrap=False), row, 2)
    return card


class _Question(QPushButton):
    def __init__(self, question: str) -> None:
        super().__init__(question)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(question)
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QPushButton { text-align: left; padding: 12px 42px 12px 16px; font-size: 15px;"
            " color: #172940; font-weight: 600; border: 1px solid transparent; border-radius: 10px; }"
            "QPushButton:hover { background: #F5F9FF; }"
            "QPushButton:checked { color: #104FA9; background: #EDF5FF; }"
            "QPushButton:focus { border-color: #70A5EC; }"
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#165BBE" if self.isChecked() else "#576B84"), 1.8,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.translate(self.width() - 24, self.height() // 2)
        dy = -2.5 if self.isChecked() else 2.5
        for dx in (-5.0, 5.0):
            painter.drawLine(QPointF(dx, -dy), QPointF(0.0, dy))
        painter.end()


def _answer(rows: tuple[tuple[str, str], ...], note: str) -> QWidget:
    body = QWidget()
    layout = QGridLayout(body)
    layout.setContentsMargins(17, 14, 17, 15)
    layout.setHorizontalSpacing(16)
    layout.setVerticalSpacing(10)
    layout.setColumnStretch(1, 1)
    for i, (topic, text) in enumerate(rows):
        key = _text(topic, "font-weight: 700; color: #223650;", wrap=False)
        layout.addWidget(key, i, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(_text(text), i, 1)
    notice = QFrame()
    notice.setObjectName("guideNote")
    notice.setStyleSheet("QFrame#guideNote { background: #FFF7E8; border-radius: 8px; }")
    line = QHBoxLayout(notice)
    line.setContentsMargins(10, 9, 10, 9)
    line.setSpacing(8)
    line.addWidget(LineIcon("warning", 19, "#915006"), 0, Qt.AlignmentFlag.AlignTop)
    line.addWidget(_text(note, "color: #784410;"), 1)
    layout.addWidget(notice, len(rows), 0, 1, 2)
    return body


class GuidePage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        root.addWidget(page_header("이용 가이드"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        stack = QVBoxLayout(body)
        stack.setContentsMargins(0, 0, 6, 0)
        stack.setSpacing(9)
        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)
        stack.addWidget(_start_table())
        stack.addSpacing(3)
        stack.addWidget(_text("자주 묻는 질문", "font-size: 17px; color: #172940; font-weight: 700;"))

        self._current: _Question | None = None
        self._reveal = QTimer(self)
        self._reveal.setSingleShot(True)
        self._reveal.timeout.connect(self._show_current)
        for question, rows, note in _HELP:
            card = _panel()
            layout = QVBoxLayout(card)
            layout.setContentsMargins(1, 1, 1, 1)
            layout.setSpacing(0)
            toggle = _Question(question)
            answer = _answer(rows, note)
            answer.hide()
            layout.addWidget(toggle)
            layout.addWidget(answer)
            toggle.toggled.connect(answer.setVisible)
            toggle.toggled.connect(lambda opened, btn=toggle: self._toggle(btn, opened))
            stack.addWidget(card)
        stack.addStretch()

        self.open_error = _text("", "color: #B42318;")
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

    def _toggle(self, btn: _Question, opened: bool) -> None:
        if not opened:
            if self._current is btn:
                self._current = None
            return
        previous, self._current = self._current, btn
        if previous is not None and previous is not btn:
            previous.setChecked(False)
        self._reveal.start(0)

    def _show_current(self) -> None:
        # Wait for the scroll area to lay out the newly visible answer.
        if self._current is None:
            return
        panel = self._current.parentWidget()
        if panel is None:
            return
        bar = self.scroll.verticalScrollBar()
        top = panel.y()
        height = self.scroll.viewport().height()
        bottom = top + panel.height() + 6
        bar.setValue(min(top, max(bar.value(), bottom - height)))

    def _open(self, action, title: str) -> None:
        self.open_error.hide()
        try:
            result = action(lambda _message: None)
        except OSError:
            result = None
        if result is None or not result.ok:
            self.open_error.setText(f"{title} 열기에 실패했어요. 담당자에게 문의해 주세요.")
            self.open_error.show()
