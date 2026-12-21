"""Program usage guide (how to use this tool)."""

from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app import actions
from app.widgets import info_row, make_card, page_header, secondary_button


class GuidePage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)
        root.addWidget(
            page_header(
                "프로그램 이용 가이드",
                "화면에 나오는 안내에 따라 VPN 문제를 점검하고 해결할 수 있어요.",
            )
        )

        flow = make_card()
        fl = QVBoxLayout(flow)
        fl.setContentsMargins(16, 16, 16, 16)
        fl.setSpacing(8)
        ft = QLabel("권장 사용 순서")
        ft.setObjectName("cardTitle")
        fl.addWidget(ft)
        for line in [
            "1. 홈에서 VPN 프로그램의 설치 상태를 확인해 주세요.",
            "2. [문제 해결 시작] 또는 왼쪽의 [VPN 문제 해결]을 눌러 주세요.",
            "3. 기본 정보를 입력하고, 겪고 있는 문제를 선택해 주세요.",
            "4. 자동 점검이 끝나면 결과에 안내된 해결 방법을 확인해 주세요.",
            "5. 복구 작업을 진행했다면 VPN을 다시 사용해 보고 문제가 해결되었는지 확인해 주세요.",
            "6. 문제가 계속되면 기술지원 자료를 ZIP 파일로 저장해 담당자에게 전달해 주세요.",
            "7. 일부 복구 작업에는 Windows 관리자 권한이 필요해요. 안내가 나오면 프로그램을 관리자 권한으로 다시 실행해 주세요.",
        ]:
            fl.addWidget(info_row(line))
        root.addWidget(flow)

        menus = make_card()
        ml = QVBoxLayout(menus)
        ml.setContentsMargins(16, 16, 16, 16)
        ml.setSpacing(8)
        mt = QLabel("메뉴 설명")
        mt.setObjectName("cardTitle")
        ml.addWidget(mt)
        for line in [
            "홈 — 설치 상태 확인 후 문제 해결 시작",
            "VPN 문제 해결 — 정보 입력, 증상 선택, 자동 점검, 해결 방법 안내",
            "기술지원 도구 — 담당자가 사용하는 개별 점검, 자료 수집, 복구 도구",
            "이용 가이드 — 이 프로그램의 이용 방법 (현재 화면)",
        ]:
            ml.addWidget(info_row(line))
        root.addWidget(menus)

        tips = make_card()
        tl = QVBoxLayout(tips)
        tl.setContentsMargins(16, 16, 16, 16)
        tl.setSpacing(8)
        tt = QLabel("주의 사항")
        tt.setObjectName("cardTitle")
        tl.addWidget(tt)
        for line in [
            "VPN 프로그램을 다시 설치하기 전에 열려 있는 브라우저와 VPN 프로그램을 종료해 주세요.",
            "VPN 프로그램 다시 설치와 네트워크 초기화는 PC 설정에 영향을 줄 수 있어요. 안내된 주의 사항을 확인한 뒤 진행해 주세요.",
            "같은 복구 작업을 반복하지 마세요. 문제가 계속되면 기술지원 자료를 먼저 저장해 주세요.",
            "저장한 기술지원 자료는 바탕 화면의 F5_VPN_Troubleshoot 폴더에서 확인할 수 있어요.",
        ]:
            tl.addWidget(info_row(line))
        root.addWidget(tips)

        b_work = secondary_button("결과 폴더 열기")
        b_work.clicked.connect(lambda: actions.open_workdir(lambda _m: None))
        root.addWidget(b_work)

        note = make_card()
        nl = QVBoxLayout(note)
        nl.setContentsMargins(16, 16, 16, 16)
        nl.setSpacing(8)
        nt = QLabel("참고 문서")
        nt.setObjectName("cardTitle")
        nl.addWidget(nt)
        nl.addWidget(
            info_row(
                "아래 문서는 VPN 사용 중 문제가 생겼을 때 참고할 수 있는 안내예요."
            )
        )
        b_pdf = secondary_button("VPN 문제 안내 문서 열기")
        b_pdf.clicked.connect(lambda: actions.open_guide_pdf(lambda _m: None))
        nl.addWidget(b_pdf)
        root.addWidget(note)

        root.addStretch(1)
