# Changelog

F5 SSL VPN Troubleshoot Tool (Ncurity) 버전별 변경 사항입니다.

형식은 [Keep a Changelog](https://keepachangelog.com/)를 참고합니다.  
버전 규칙·구 태그 대조는 [docs/VERSIONING.md](docs/VERSIONING.md)를 따릅니다.

각 항목의 `이전 표기`는 재매핑 전 GitHub 태그입니다(태그는 삭제하지 않음).

---

## [1.9.5] — 2026-12-09

> 분류: Patch

### Fixed
- 삭제 후 재설치 클릭 시 GUI 응답 없음: 메인 스레드에서 PowerShell 버전/Authenticode 조회로 Worker 시작 전에 멈추던 문제
- 설치 파일 목록·사전 검사는 `Path.stat`(+ Win32 FileVersion)만 사용, Authenticode는 Worker에서만 참고 기록
- `Desktop\F5_VPN_Troubleshoot\reinstall_debug.log`에 재설치 단계 즉시 flush 로그 추가

---

## [1.9.4] — 2026-12-08

> 분류: Patch

### Changed
- Edge Client 설치 파일 번들/`resources/installers` 필수 의존 제거 — exe와 같은 폴더 검색 + 찾아보기 선택
- 삭제 후 재설치 시 설치 파일 선선택(0/1/2+ 후보), 취소·사전 검사 실패 시 삭제·조치 후 재검사 미실행
- 외부 Authenticode·파일명·승인 해시/버전을 설치 필수 조건에서 제거 (NotSigned로 차단·Sectigo 권장하지 않음)
- 이슈별 「설치 파일」 검사는 참고용으로만 표시

### Fixed
- Customized Edge Client 패키지(NotSigned)가 설치 단계에서 차단되던 문제

---

## [1.9.3] — 2026-12-07

> 분류: Patch

### Fixed
- 삭제 후 재설치 시 MSI 미종료로 인한 「Another installation is in progress」 및 구성 요소 누락 수정
- `f5wininfo /r` 프로세스 종료·Windows Installer 유휴(강제 종료 없음)·클린 삭제 검증 후에만 설치 진행
- 설치 완료를 필수 구성 요소(Edge Client·Network Access·Application Tunnels·Component Installer)로 판정
- 단계별 시각·명령·종료 코드 로그 및 중복 실행 방지

---

## [1.9.2] — 2026-12-07

> 분류: Patch

### Fixed
- Edge Client 삭제·재설치 안정화 (설치 파일 검증 후 삭제, 레거시 폴더만으로 삭제 성공 판정 금지)
- 설치 프로그램 실행 성공과 실제 설치 완료 판정 분리
- 삭제/재설치 후 전용 재검사(`verify_edge_removed` / `verify_edge_installed`) — 삭제 후 일반 Health를 복구 실패로 오인하지 않음
- f5wininfo는 번들 원본만 신뢰하고 작업 폴더 임의 실행 파일 재사용 방지
- 진단 결과 「설치 파일 실행」에도 동일 검증 기준 적용

---

## [1.9.1] — 2026-12-07

> 분류: Patch

### Fixed
- 홈 「시작 전 확인」 카드 제거 — 사용자에게 체크리스트처럼 보이던 불친절한 안내 정리
- VPN Client 설치 상태를 한눈에 보이도록 재구성 (한글 상태, 집계 배지, 주의 항목 강조, 2열 전체 항목)

---

## [1.9.0] — 2026-12-07

> 이전 표기: 1.6.0 · 분류: Minor

### Added
- VPN 연결 실시간 모니터링 (시간·간격 지정, 중지 가능)
- Endpoint Inspection / 브라우저 VPN Helper 상세 수집
- Windows 보안 상태 수집 (백신·방화벽·HVCI 등, 설정 변경 없음)
- MSI 설치 실패 분석 (TEMP·디스크·MsiInstaller 이벤트)
- 이슈 발생 시각 기준 이벤트 필터 수집
- 환경 정보 자동 수집 보강 (호스트·관리자·systeminfo 요약·WinHTTP 프록시)

### Removed
- 홈 「전체 점검 한 번에 실행」 버튼 (피드백 2차 범위와 무관한 UI)

---

## [1.8.1] — 2026-12-07

> 이전 표기: 1.5.1 · 분류: Patch

### Fixed
- 홈 설치 상태 항목이 가로로 잘리던 표시를 2줄 레이아웃으로 수정

---

## [1.8.0] — 2026-12-07

> 이전 표기: 1.5.0 · 분류: Minor

### Added
- Healthy / Warning / Unhealthy / NotChecked 설치 상태 분리 및 홈 항목별 표시
- VPN 연결 전·후 스냅샷 비교, 목적지 통신 테스트
- F5 구성 요소 상세 조회, F5 로그 주요 오류 패턴 자동 추출
- 진단 결과 타임스탬프 폴더 + ZIP 저장
- 이슈별 조치: 인증 / Endpoint Check / 브라우저 / 재접속 / 업데이트 / VPN 종료 후 인터넷 추가
- 사용자 정보 자동 수집(OS·호스트·관리자 여부 등)

### Changed
- 관리자 진단에서 복구 작업(인증서 설치 등) 제거 — 진단·수집만 수행
- 복구 도구 실행 후 관련 재검사 자동 실행, 고위험 작업 영향도 안내
- 개별 도구 수집 기능은 사용자 정보 없이도 실행 가능

---

## [1.7.1] — 2026-12-03

> 이전 표기: 1.4.4 · 분류: Patch

### Changed
- 홈에서 중복되던 「단말기 조치」 바로가기 제거 — 환경 분석·임시 조치·삭제/재설치는 [개별 도구]에서만
- 「이용 가이드」를 프로그램 사용법 안내로 교체 (사용자 이슈 PDF는 참고 문서로 분리)

---

## [1.7.0] — 2026-11-24

> 이전 표기: 1.4.3 · 분류: Minor

### Fixed
- 실행 시 PowerShell/콘솔 창이 여러 번 깜빡이던 문제 (CREATE_NO_WINDOW + SW_HIDE, Miniport/안정성/인증서 경로에서 불필요 PS 제거)
- 사용자 정보 미입력 시 이슈별 조치·개별 도구·환경 분석·임시 조치 차단 복구

### Added
- 홈에서 설치 상태 자동 Healthy/Unhealthy 확인
- 홈에 단말기 환경 분석 · 임시 조치 · 삭제/재설치 바로가기 복구
- `build_exe.bat` — onefile exe 배포 (`F5_SSL_VPN_Troubleshoot.exe`, UAC 관리자)

---

## [1.6.1] — 2026-11-24

> 이전 표기: 1.4.2 · 분류: Patch

### Fixed
- 사용자에게 불필요한 안내 문구 제거 (조용히 실행, 잔여물 가능 등)
- Sectigo 인증서 검사: certmgr와 동일하게 PowerShell `Cert:` 저장소로 확인
- 인증서 설치 시 certutil 팝업 대신 조용한 Import-Certificate 사용

### Changed
- 「결과 저장 후 관리자 문의」 버튼 제거
- 「결과 저장」 시 점검 요약 + 환경 정보 + 이벤트 로그 + F5 리포트 수집 후 작업 폴더 자동 열기

---

## [1.6.0] — 2026-11-19

> 이전 표기: 1.4.1 · 분류: Minor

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

## [1.5.0] — 2026-11-19

> 이전 표기: 1.4.0 · 분류: Minor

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

## [1.4.1] — 2026-11-19

> 이전 표기: 1.3.1 · 분류: Patch

### Fixed
- 사이드바 기반 **기존 UI 복원** (홈 / 사용자 정보 / 이슈별 조치 / 개별 도구 / 가이드)

### Changed
- 사용자·관리자 화면을 통째로 바꾸지 않고, 신규 증상 점검을 **이슈별 조치**에 통합
- 관리자 진단은 별도 메뉴로 유지

---

## [1.4.0] — 2026-11-19

> 이전 표기: 1.3.0 · 분류: Minor

### Added
- 일반 사용자용 증상 카드 + 전체 점검 + 결과 화면 (초안)
- 조치 후 **다시 점검** 흐름

### Changed
- (이후 1.4.1에서 기존 사이드바 UI로 재정리)

---

## [1.3.0] — 2026-11-19

> 이전 표기: 1.2.2 · 분류: Minor

### Changed
- 루트/중간 인증서: Entrust → **Sectigo Public Code Signing Root R46 / CA EV R36**
- 설치 시 Root 저장소와 CA(중간) 저장소로 각각 등록

---

## [1.2.1] — 2026-11-19

> 이전 표기: 1.2.1 · 분류: Patch

### Fixed
- 최신 Edge Client 경로(`Program Files (x86)\F5 VPN`, Downloaded Program Files) 기준으로 헬스 체크
- 구형 `F5 Networks\Edge Client` 폴더 없음만으로 Unhealthy 판정하던 문제 수정

### Added
- 재설치용 `resources/installers/` (예: BIGIPEdgeClient_v7274.exe)

---

## [1.2.0] — 2026-11-19

> 이전 표기: 1.2.0 · 분류: Minor

### Added
- 실행 시(당시) Edge Client **Healthy / Unhealthy** 표시
- 단말기 환경 분석 (환경 정보 · 이벤트 · 안정성 · 헬스)
- 개별 도구 섹션: 환경 분석 / 임시 조치 / 삭제·재설치
- Edge Client 삭제 후 재설치 액션

---

## [1.1.5] — 2026-11

> 이전 표기: 1.1.5 · 초판 (번호 유지)

### Added
- F5 SSL VPN 트러블슈팅 GUI (PyQt6)
- 이슈별 단계 조치, 개별 도구, 사용자 정보, 가이드 PDF
- f5wininfo 기반 삭제(`/r`) 및 HTML 진단 리포트(NA+RA)
- 관리자 권한 실행, 콘솔 숨김, 앱 아이콘
- CP949/OEM 콘솔 출력 디코딩
- onefile 배포용 빌드 스크립트 지원

---

## 버전 요약 (재매핑 축)

| 버전 | 분류 | 핵심 | 이전 표기 |
|------|------|------|-----------|
| 1.9.5 | Patch | 삭제 후 재설치 GUI 응답 없음 수정 | — |
| 1.9.4 | Patch | 외부 설치 파일 선택·서명 필수 검증 제거 | — |
| 1.9.3 | Patch | 삭제 후 재설치 MSI 경합·구성 요소 누락 수정 | — |
| 1.9.2 | Patch | Edge Client 삭제·재설치 안정화 | — |
| 1.9.1 | Patch | 홈 설치 상태·안내 UI | — |
| 1.9.0 | Minor | 피드백 2차 (모니터·보안/MSI·Endpoint·이벤트) | 1.6.0 |
| 1.8.1 | Patch | 홈 상태 줄바꿈 | 1.5.1 |
| 1.8.0 | Minor | 피드백 1차 (비교·ZIP·로그 분석) | 1.5.0 |
| 1.7.1 | Patch | 홈/가이드 UI 정리 | 1.4.4 |
| 1.7.0 | Minor | 홈 헬스·onefile 배포 | 1.4.3 |
| 1.6.1 | Patch | 문구·인증서 검사 안정화 | 1.4.2 |
| 1.6.0 | Minor | 해결 버튼·도메인 연동 | 1.4.1 |
| 1.5.0 | Minor | 진단 분류 엔진 | 1.4.0 |
| 1.4.1 | Patch | UI 복원·이슈별 통합 | 1.3.1 |
| 1.4.0 | Minor | 증상 점검 초안 | 1.3.0 |
| 1.3.0 | Minor | Sectigo 인증서 | 1.2.2 |
| 1.2.1 | Patch | 최신 F5 VPN 경로 헬스 | 1.2.1 |
| 1.2.0 | Minor | 헬스·환경 분석·재설치 | 1.2.0 |
| 1.1.5 | — | GUI 초판 | 1.1.5 |
