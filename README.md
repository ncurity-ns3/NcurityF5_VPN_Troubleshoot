# F5 SSL VPN Troubleshoot Tool

F5 BIG-IP Edge Client SSL VPN 이슈를 **증상 선택 → 자동 점검 → 해결/관리자 안내**로 다루는 Windows 도구입니다.  
기존 `VPN_Troubleshooting.bat` 일괄 실행을 GUI로 분리했고, `(엔큐리티) SW VPN 사용자이슈 가이드_v1`을 반영했습니다.

디자인(사이드바 + 카드 + 블루 액센트)은 [NcurityF5_Tool](https://github.com/ncurity-ns3/NcurityF5_Tool)과 동일한 토큰을 사용합니다.  
고객 전달을 고려해 **브랜드 로고는 UI에 표시하지 않습니다.**

현재 버전: **1.9.6** — 변경 이력은 [CHANGELOG.md](CHANGELOG.md), 버전 규칙은 [docs/VERSIONING.md](docs/VERSIONING.md), 릴리즈 노트는 [docs/releases](docs/releases) 를 참고하세요.

## 실행 (배포용 exe)

고객 PC에는 Python이 필요 없습니다. 아래 exe만 전달하세요.

```
dist\F5_SSL_VPN_Troubleshoot_Release\F5_SSL_VPN_Troubleshoot.exe
```

더블클릭하면 UAC(관리자) 확인 후 실행됩니다.

exe 다시 만들기:

```bat
build_exe.bat
```

## 실행 (개발)

```bat
run.bat
```

또는 `pythonw main.pyw` / 로그가 필요하면 `python main.py`.

## 구성

| 영역 | 설명 |
|------|------|
| 홈 | 설치 상태 확인(수동) · 환경 분석 |
| 이슈별 조치 | 전체 점검 + 증상 8개 자동 진단 (PC/관리자/보류 구분) |
| 개별 도구 | 환경 분석 · 임시 조치 · 삭제/재설치 |
| 관리자 진단 | 체크리스트 선택 점검 |
| 가이드 | PDF 요약 + 열기 |

`resources/config.json` 에 `vpn_fqdn`, `internal_test_hosts` 등을 넣으면 서버·내부 접속 진단이 정확해집니다. 이 값은 로컬 실행에만 사용하고 커밋하지 마세요. 값이 있으면 공개 배포용 빌드가 중단됩니다.

번들 리소스 (exe에 포함되는 파일 전체 목록은 `scripts/release_resources.py`의 `RELEASE_FILES`):

- `resources/config.json` — 진단·승인 설정
- `resources/tools/f5wininfo.exe` — Edge Client 삭제(`/r`)에 필요
- `resources/guide/SW_VPN_User_Issue_Guide_v1.pdf`
- `resources/certs/sectigo_*.cer` — Sectigo Code Signing Root R46 / CA EV R36
- `resources/branding/app_icon.*`, `resources/icons/` 일부 — 프로그램 아이콘
- Edge Client 설치 파일 — exe와 같은 폴더에 두거나 「삭제 후 재설치」에서 직접 선택 (번들 필수 아님)

결과는 바탕화면 `F5_VPN_Troubleshoot` 폴더에 저장됩니다.

## 예: 「초기화 중」

1. WAN Miniport 삭제  
2. Miniport 재검색/재설치  
3. VPN 서비스 재시작  
4. Edge Client 삭제 (`f5wininfo /r`)  
5. (선택) SFC  
6. 재부팅 → Edge Client 재설치  

각 단계는 **실행** 버튼으로 개별 수행하거나, **남은 단계 순서대로 실행**으로 일괄 수행할 수 있습니다.

## PyInstaller

`build_exe.bat` 이 onefile + 관리자 매니페스트(`--uac-admin`)로 빌드합니다.  
필요한 리소스만 `--add-data`로 하나씩 지정합니다. `resources` 폴더 전체를 포함하지 마세요. 고객사 설치 파일이 exe에 들어갈 수 있습니다.
빌드 전후에 `scripts/release_resources.py`가 누락된 리소스와 포함되면 안 되는 파일을 검사하고, 문제가 있으면 빌드를 중단합니다.
`config.json`은 `PUBLIC_CONFIG`에 적힌 공개 기본값과 같아야 합니다. 빌드 전, EXE 생성 후, 패키징 후에 각각 확인합니다.
`.spec` 파일로 직접 빌드하면 이 검사를 거치지 않습니다. 항상 `build_exe.bat`을 사용하고, 릴리스에 올리기 전에 `python scripts/release_resources.py package dist`가 통과하는지 확인하세요.
새 리소스를 추가하면 `RELEASE_FILES`와 `build_exe.bat`을 함께 수정하세요. Edge Client 설치 파일은 고객사별로 별도 배포합니다.

`legacy/VPN_Troubleshooting.bat`은 이전 버전 보관용입니다. 상태를 확인하지 않고 WAN Miniport를 삭제하므로 실행하거나 배포하지 마세요.
