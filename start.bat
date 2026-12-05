@echo off
rem Launch May BD2 Auto from portable runtime or source virtualenv.
cd /d "%~dp0"
if exist "MayBD2Auto.exe" (
    start "" "MayBD2Auto.exe"
    exit /b 0
)
if exist "runtime\pythonw.exe" (
    start "" "runtime\pythonw.exe" main.py
    exit /b 0
)
if exist ".venv\Scripts\python.exe" goto run
chcp 65001 >nul
echo.
echo   这是 May BD2 Auto 的源码仓库，不是开箱即用的便携版。
echo   普通用户请前往 Releases 下载便携版压缩包，解压后双击 MayBD2Auto.exe 即可运行：
echo   https://github.com/mxh110708/may-bd2-auto/releases/latest
echo.
echo   开发者请先按 README「从源码运行」创建 .venv，或执行 scripts\build_portable.ps1 构建便携版。
echo.
start "" "https://github.com/mxh110708/may-bd2-auto/releases/latest"
pause
exit /b 1

:run
".venv\Scripts\python.exe" main.py
