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
                "일반 사용자는 VPN 문제 해결 안내를 따라가면 됩니다.",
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
            "1. 가능하면 관리자 권한으로 실행합니다. (일부 복구에 필요)",
            "2. 홈에서 VPN 프로그램 설치 상태를 확인합니다.",
            "3. [문제 해결 시작] 또는 좌측 [VPN 문제 해결]로 들어갑니다.",
            "4. 정보 입력 → 증상 선택 → 자동 진단 → 권장 조치 순으로 진행합니다.",
            "5. 복구 후에는 자동 재점검이 이어지며, 실제 VPN 연결로 해결 여부를 확인합니다.",
            "6. 해결되지 않으면 기술지원 자료를 ZIP으로 저장해 담당자에게 전달합니다.",
            "7. 엔지니어용 개별 작업은 [기술지원 도구] 탭에서 실행합니다.",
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
            "VPN 문제 해결 — 정보 입력·증상 선택·진단·조치 안내",
            "기술지원 도구 — 엔지니어용 개별 진단·수집·복구 도구",
            "이용 가이드 — 이 프로그램 이용 방법(현재 화면)",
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
            "Edge Client 삭제·재설치 전에 관련 브라우저/프로그램을 종료하세요.",
            "삭제·재설치·네트워크 초기화는 영향이 크니 확인 후 실행하세요.",
            "임의로 CRL 해제·netsh 초기화를 반복하지 마세요. 진단 결과를 먼저 저장하세요.",
            "결과는 바탕화면의 F5_VPN_Troubleshoot(진단 결과·개별 도구 결과)에 저장됩니다.",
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
                "아래 문서는 VPN 사용자 이슈 대응 참고용입니다. 이 프로그램 사용법과는 별개입니다."
            )
        )
        b_pdf = secondary_button("사용자 이슈 가이드 문서 열기")
        b_pdf.clicked.connect(lambda: actions.open_guide_pdf(lambda _m: None))
        nl.addWidget(b_pdf)
        root.addWidget(note)

        root.addStretch(1)
