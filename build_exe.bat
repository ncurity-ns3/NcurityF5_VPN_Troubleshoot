@echo off
setlocal
cd /d "%~dp0"

echo [1/6] Dependencies...
python -m pip install -r requirements.txt pyinstaller -q
if errorlevel 1 exit /b 1

echo [2/6] Checking release resources...
python scripts\release_resources.py source
if errorlevel 1 exit /b 1

echo [3/6] Building onefile exe (PyInstaller)...
REM Avoid --clean: OneDrive/AV often locks build\ and fails with Access Denied.
REM List resources one by one. Never add the whole resources folder: it can hold
REM customer installers. scripts\release_resources.py checks this list.
python -m PyInstaller --noconfirm --windowed --onefile --uac-admin ^
  --name "F5_SSL_VPN_Troubleshoot" ^
  --icon "resources\branding\app_icon.ico" ^
  --add-data "resources\config.json;resources" ^
  --add-data "resources\branding\app_icon.ico;resources\branding" ^
  --add-data "resources\branding\app_icon.png;resources\branding" ^
  --add-data "resources\certs\sectigo_public_code_signing_ca_ev_r36.cer;resources\certs" ^
  --add-data "resources\certs\sectigo_public_code_signing_root_r46.cer;resources\certs" ^
  --add-data "resources\guide\SW_VPN_User_Issue_Guide_v1.pdf;resources\guide" ^
  --add-data "resources\icons\calendar.svg;resources\icons" ^
  --add-data "resources\icons\check_white.svg;resources\icons" ^
  --add-data "resources\icons\chevron_down.svg;resources\icons" ^
  --add-data "resources\tools\f5wininfo.exe;resources\tools" ^
  main.py
if errorlevel 1 exit /b 1

echo [4/6] Checking exe contents...
python scripts\release_resources.py exe "dist\F5_SSL_VPN_Troubleshoot.exe"
if errorlevel 1 exit /b 1

echo [5/6] Release folder and zip...
if not exist "dist\F5_SSL_VPN_Troubleshoot_Release" mkdir "dist\F5_SSL_VPN_Troubleshoot_Release"
copy /y "dist\F5_SSL_VPN_Troubleshoot.exe" "dist\F5_SSL_VPN_Troubleshoot_Release\" >nul
if errorlevel 1 exit /b 1
powershell -NoProfile -Command "Compress-Archive -Path 'dist\F5_SSL_VPN_Troubleshoot_Release\F5_SSL_VPN_Troubleshoot.exe' -DestinationPath 'dist\F5_SSL_VPN_Troubleshoot_Tool.zip' -Force"
if errorlevel 1 exit /b 1

echo [6/6] Checking release package...
python scripts\release_resources.py package dist
if errorlevel 1 exit /b 1

echo.
echo Done:
echo   dist\F5_SSL_VPN_Troubleshoot_Release\F5_SSL_VPN_Troubleshoot.exe
echo   dist\F5_SSL_VPN_Troubleshoot_Tool.zip
echo Double-click the exe (UAC admin). Python is not required.
endlocal
