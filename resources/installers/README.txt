(참고) 이 폴더는 더 이상 필수 설치 파일 위치가 아닙니다.

Edge Client 설치 파일은 트러블슈팅 프로그램 실행 파일과 같은 폴더에 두거나,
「삭제 후 재설치」/「설치 파일 실행」에서 「찾아보기」로 직접 선택하세요.

지원 형식: .exe / .msi
- 파일명과 버전은 승인 기준으로 사용하지 않습니다.
- 다음 중 하나를 만족하는 파일만 설치와 재설치에 사용할 수 있습니다.
  1) SHA-256 해시가 config.json의 approved_installer_sha256에 등록된 파일
  2) 서명이 유효하고, 서명자가 expected_signer와 정확히 일치하며,
     파일 정보가 BIG-IP Edge Client 설치 패키지인 파일
- 고객사용으로 만든 Edge Client 설치 파일은 보통 서명이 없습니다(NotSigned).
  이런 파일은 해시를 먼저 등록해야 합니다.
- F5가 서명한 다른 프로그램(f5wininfo, Component Installer 등)은 사용할 수 없습니다.
- 프로그램 자체(F5_SSL_VPN_Troubleshoot.exe)와 f5wininfo.exe 는 설치 후보에서 제외됩니다.

설치 파일을 선택하지 않았거나 승인을 확인할 수 없으면 삭제를 진행하지 않습니다.

참고: 최신 Edge Client는 Program Files (x86)\F5 VPN 에 설치됩니다.
(구형 F5 Networks\Edge Client 경로만 없어도 Unhealthy가 아닙니다.)
