@echo off
setlocal
cd /d "%~dp0"
py -3.11 -m venv .venv || goto error
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto error
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean JARVIS.spec || goto error
echo Build ready: dist\JARVIS.exe
pause
exit /b 0
:error
echo Build failed. Check Python 3.11 x64, pip and internet access.
pause
exit /b 1
