@echo off
setlocal
cd /d "%~dp0"
rem Первый запуск: создаёт .venv и ставит зависимости. Дальше просто запускает JARVIS.
if not exist .venv\Scripts\python.exe (
  py -3.11 -m venv .venv || py -3.12 -m venv .venv || goto error
  .venv\Scripts\python.exe -m pip install --upgrade pip || goto error
  .venv\Scripts\python.exe -m pip install -r requirements.txt || goto error
)
start "" .venv\Scripts\pythonw.exe jarvis_app.py
exit /b 0
:error
echo Не удалось подготовить окружение. Нужен Python 3.11 или 3.12 x64 и интернет.
pause
exit /b 1
