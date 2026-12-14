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
                "이 도구를 어떤 순서로 쓰고, 메뉴가 무엇을 하는지 안내합니다.",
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
            "1. 관리자 권한으로 실행 — Miniport·서비스·삭제 등에 필요합니다.",
            "2. [사용자 정보] 입력 — 이슈별 조치·복구 전에 계정·발생 시간·VPN 도메인을 입력합니다. (환경 분석·스냅샷 등 수집은 미입력에서도 가능)",
            "3. 홈의 설치 상태(정상 / 주의 필요 / 문제 있음)를 확인합니다. 「주의 필요」는 확인이 필요한 항목이 있다는 뜻입니다.",
            "4. 증상이 분명하면 [이슈별 조치]에서 해당 항목을 선택해 자동 점검을 실행합니다.",
            "5. [개별 도구]에서 연결 전·후 비교, 목적지 통신 테스트, F5 로그 분석, 임시 조치·삭제/재설치를 실행합니다.",
            "6. 복구 작업 후에는 관련 항목이 자동으로 재검사됩니다. 결과는 ZIP으로 저장해 담당자에게 전달합니다.",
        ]:
            fl.addWidget(info_row(f"• {line}"))
        root.addWidget(flow)

        menus = make_card()
        ml = QVBoxLayout(menus)
        ml.setContentsMargins(16, 16, 16, 16)
        ml.setSpacing(8)
        mt = QLabel("메뉴 설명")
        mt.setObjectName("cardTitle")
        ml.addWidget(mt)
        for line in [
            "홈 — 설치 상태 자동 확인, 주요 메뉴 바로가기",
            "사용자 정보 — 사례 식별·VPN 도메인(DNS/HTTPS 점검용). 조치 전 필수",
            "이슈별 조치 — 증상 선택 → 자동 진단 → 해결 또는 관리자 안내",
            "개별 도구 — 환경 분석 / 임시 조치 / Edge Client 삭제·재설치",
            "관리자 진단 — 엔지니어용 선택 점검",
            "가이드 — 이 프로그램 이용 방법(현재 화면)",
        ]:
            ml.addWidget(info_row(f"• {line}"))
        root.addWidget(menus)

        tips = make_card()
        tl = QVBoxLayout(tips)
        tl.setContentsMargins(16, 16, 16, 16)
        tl.setSpacing(8)
        tt = QLabel("주의 사항")
        tt.setObjectName("cardTitle")
        tl.addWidget(tt)
        for line in [
            "조치 전 브라우저를 모두 종료하세요.",
            "삭제·재설치·네트워크 초기화는 영향이 크니 확인 후 실행하세요.",
            "임의로 CRL 해제·netsh 초기화를 반복하지 마세요. 진단 결과를 먼저 저장하세요.",
            "결과는 바탕화면의 F5_VPN_Troubleshoot(진단 결과·개별 도구 결과)에 저장됩니다.",
        ]:
            tl.addWidget(info_row(f"• {line}"))
        root.addWidget(tips)

        b_work = secondary_button("작업 폴더 열기")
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
