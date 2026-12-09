@echo off
title Sistema de Escala - Posto de Combustiveis
cd /d "%~dp0"

echo Iniciando servidor da escala...
start /min "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000

pause