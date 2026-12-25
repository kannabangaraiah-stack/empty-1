@echo off
cd /d "%~dp0"
rem Prefer a Python version that this app supports, also when a newer one is installed.
for %%v in (3.13 3.14 3.12 3.11 3.10) do (
  py -%%v -c "" >nul 2>nul && set "PICK=py -%%v" && goto run
)
set "PICK=python"
:run
%PICK% start.py
pause
