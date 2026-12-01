@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Dependencies...
python -m pip install -r requirements.txt pyinstaller -q
if errorlevel 1 exit /b 1

echo [2/4] Building onefile exe (PyInstaller)...
REM Avoid --clean: OneDrive/AV often locks build\ and fails with Access Denied.
python -m PyInstaller --noconfirm --windowed --onefile --uac-admin ^
  --name "F5_SSL_VPN_Troubleshoot" ^
  --icon "resources\branding\app_icon.ico" ^
  --add-data "resources;resources" ^
  main.py
if errorlevel 1 exit /b 1

echo [3/4] Release folder...
if not exist "dist\F5_SSL_VPN_Troubleshoot_Release" mkdir "dist\F5_SSL_VPN_Troubleshoot_Release"
copy /y "dist\F5_SSL_VPN_Troubleshoot.exe" "dist\F5_SSL_VPN_Troubleshoot_Release\" >nul
if errorlevel 1 exit /b 1

echo [4/4] Zip...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\F5_SSL_VPN_Troubleshoot_Release\F5_SSL_VPN_Troubleshoot.exe' -DestinationPath 'dist\F5_SSL_VPN_Troubleshoot_Tool.zip' -Force"

echo.
echo Done:
echo   dist\F5_SSL_VPN_Troubleshoot_Release\F5_SSL_VPN_Troubleshoot.exe
echo   dist\F5_SSL_VPN_Troubleshoot_Tool.zip
echo Double-click the exe (UAC admin). Python is not required.
endlocal
