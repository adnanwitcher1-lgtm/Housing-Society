@echo off
cd /d "%~dp0.."
call venv\Scripts\activate.bat
echo ===== %date% %time% run_scheduled %* >> logs\scheduled.log
python manage.py run_scheduled %* >> logs\scheduled.log 2>&1