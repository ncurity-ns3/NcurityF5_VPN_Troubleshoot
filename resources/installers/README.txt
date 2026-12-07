Edge Client 설치 파일을 이 폴더에 넣어 주세요.

지원 형식: .msi / .exe
권장 파일명 예: BIGIPEdgeClient_v7274.exe

「삭제 후 재설치」 및 진단 결과의 「설치 파일 실행」은
수정 시간이 아닌 승인·서명 검증을 통과한 파일만 실행합니다.

resources/config.json 에서 선택적으로 지정할 수 있습니다.
- approved_installer_names: 허용 파일명 목록 (비우면 이름 패턴·버전 접두어 사용)
- approved_installer_name_prefixes: 예) ["BIGIPEdgeClient"]
- approved_installer_sha256: { "파일명": "sha256..." } (제공된 값만 비교, 임의 생성 없음)
- approved_client_version_prefix / expected_signer

설치 파일이 없거나 검증 실패 시 재설치는 기존 클라이언트를 삭제하지 않습니다.

참고: 최신 Edge Client는 Program Files (x86)\F5 VPN 에 설치됩니다.
(구형 F5 Networks\Edge Client 경로만 없어도 Unhealthy가 아닙니다.)
