@echo off
REM Double-click to open the SQLPad IDE on the real MySQL server installed on this
REM computer (needs pymysql and %USERPROFILE%\.sqlpad_server.cnf; see README).
REM Without MySQL it says so and opens the MySQL emulator instead.
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\anaconda3\pythonw.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\anaconda3\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
start "" "%PY%" -m sqlpad -d mysql_server ide
endlocal
