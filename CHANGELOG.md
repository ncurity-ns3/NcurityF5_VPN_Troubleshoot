# Changelog

F5 SSL VPN Troubleshoot Tool (Ncurity) 버전별 변경 사항입니다.

형식은 [Keep a Changelog](https://keepachangelog.com/)를 참고합니다.

---

## [1.4.4] — 2026-12-03

### Changed
- 홈에서 중복되던 「단말기 조치」 바로가기 제거 — 환경 분석·임시 조치·삭제/재설치는 [개별 도구]에서만
- 「이용 가이드」를 프로그램 사용법 안내로 교체 (사용자 이슈 PDF는 참고 문서로 분리)

---

## [1.4.3] — 2026-11-24

### Fixed
- 실행 시 PowerShell/콘솔 창이 여러 번 깜빡이던 문제 (CREATE_NO_WINDOW + SW_HIDE, Miniport/안정성/인증서 경로에서 불필요 PS 제거)
- 사용자 정보 미입력 시 이슈별 조치·개별 도구·환경 분석·임시 조치 차단 복구

### Added
- 홈에서 설치 상태 자동 Healthy/Unhealthy 확인
- 홈에 단말기 환경 분석 · 임시 조치 · 삭제/재설치 바로가기 복구
- `build_exe.bat` — onefile exe 배포 (`F5_SSL_VPN_Troubleshoot.exe`, UAC 관리자)

---

## [1.4.2] — 2026-11-24

### Fixed
- 사용자에게 불필요한 안내 문구 제거 (조용히 실행, 잔여물 가능 등)
- Sectigo 인증서 검사: certmgr와 동일하게 PowerShell `Cert:` 저장소로 확인
- 인증서 설치 시 certutil 팝업 대신 조용한 Import-Certificate 사용

### Changed
- 「결과 저장 후 관리자 문의」 버튼 제거
- 「결과 저장」 시 점검 요약 + 환경 정보 + 이벤트 로그 + F5 리포트 수집 후 작업 폴더 자동 열기

---

## [1.4.1] — 2026-11-19

### Fixed
- Sectigo 인증서 검사: **컴퓨터 저장소 + 현재 사용자 저장소**를 모두 확인
- 중간(CA EV R36)만 있고 루트(R46)가 없을 때 원인을 구체적으로 표시
- 설치 파일 서명 실패 시 인증서 미설치와 연결해 「인증서 설치」로 유도

### Added
- 점검 결과 화면의 **해결 버튼**: 인증서 설치 / VPN 다시 실행 / 설치 파일 실행
- 관리자 확인이 필요한 항목은 결과 저장 후 문의하도록 안내
- 「사용자 정보」의 **VPN 접속 도메인**을 DNS·HTTPS 점검에 사용
- 오류 메시지 문구를 「연결 시 오류 메시지」 진단 분기에 사용

### Changed
- 이슈 메뉴 8개 재구성 (`초기화 중` = 연결 이후 터널 초기화로 분리)
- 인증서 설치 시 LocalMachine + CurrentUser Root/CA에 동시 등록

---

## [1.4.0] — 2026-11-19

### Added
- 공통 진단 엔진 및 결과 분류: **정상 / PC 문제 / 주의 / 관리자 / 보류**
- `resources/config.json` (vpn_fqdn, 터널 정책, 내부 테스트 호스트 등)
- 관리자 진단 체크리스트 메뉴

### Changed
- 홈의 VPN Client 설치 상태: **시작 시 자동 실행 제거** → 「설치 상태 확인」 수동 실행
- 콘솔/PowerShell 창이 뜨지 않도록 `CREATE_NO_WINDOW` 적용
- 「단계별 조치(기존)」 목록 제거, 증상 선택 + 자동 점검 중심으로 정리
- Entrust → **Sectigo** 코드 서명 체인 기준으로 인증서 기능 정리

---

## [1.3.1] — 2026-11-19

### Fixed
- 사이드바 기반 **기존 UI 복원** (홈 / 사용자 정보 / 이슈별 조치 / 개별 도구 / 가이드)

### Changed
- 사용자·관리자 화면을 통째로 바꾸지 않고, 신규 증상 점검을 **이슈별 조치**에 통합
- 관리자 진단은 별도 메뉴로 유지

---

## [1.3.0] — 2026-11-19

### Added
- 일반 사용자용 증상 카드 + 전체 점검 + 결과 화면 (초안)
- 조치 후 **다시 점검** 흐름

### Changed
- (이후 1.3.1에서 기존 사이드바 UI로 재정리)

---

## [1.2.2] — 2026-11-19

### Changed
- 루트/중간 인증서: Entrust → **Sectigo Public Code Signing Root R46 / CA EV R36**
- 설치 시 Root 저장소와 CA(중간) 저장소로 각각 등록

---

## [1.2.1] — 2026-11-19

### Fixed
- 최신 Edge Client 경로(`Program Files (x86)\F5 VPN`, Downloaded Program Files) 기준으로 헬스 체크
- 구형 `F5 Networks\Edge Client` 폴더 없음만으로 Unhealthy 판정하던 문제 수정

### Added
- 재설치용 `resources/installers/` (예: BIGIPEdgeClient_v7274.exe)

---

## [1.2.0] — 2026-11-19

### Added
- 실행 시(당시) Edge Client **Healthy / Unhealthy** 표시
- 단말기 환경 분석 (환경 정보 · 이벤트 · 안정성 · 헬스)
- 개별 도구 섹션: 환경 분석 / 임시 조치 / 삭제·재설치
- Edge Client 삭제 후 재설치 액션

---

## [1.1.5] — 2026-11

### Added
- F5 SSL VPN 트러블슈팅 GUI (PyQt6)
- 이슈별 단계 조치, 개별 도구, 사용자 정보, 가이드 PDF
- f5wininfo 기반 삭제(`/r`) 및 HTML 진단 리포트(NA+RA)
- 관리자 권한 실행, 콘솔 숨김, 앱 아이콘
- CP949/OEM 콘솔 출력 디코딩
- onefile 배포용 빌드 스크립트 지원

---

## 버전 태그 요약

| 버전 | 핵심 |
|------|------|
| 1.1.5 | GUI 기반 트러블슈팅 도구 초판 |
| 1.2.0 | 헬스·환경 분석·재설치 |
| 1.2.1 | 최신 F5 VPN 설치 경로 헬스 |
| 1.2.2 | Sectigo 인증서 |
| 1.3.0 | 사용자 증상 점검 초안 |
| 1.3.1 | 기존 UI 유지 + 이슈별 조치 통합 |
| 1.4.0 | 진단 분류·수동 헬스·증상 8개 |
| 1.4.1 | 인증서 오탐 수정·해결 버튼·도메인 연동 |
