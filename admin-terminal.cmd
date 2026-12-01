@echo off
chcp 65001 >nul
setlocal
net session >nul 2>&1
if %errorlevel% equ 0 goto run
echo 正在请求管理员权限（会弹出 UAC 确认）...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
exit /b

:run
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
call ".venv\Scripts\activate.bat"
echo.
echo   已进入管理员环境，当前目录：%CD%
echo   建议先跑： sniper doctor
echo   真实点击： sniper snipe-flow --live
echo   连点抢购： sniper snipe-flow --live --burst
echo   刷新循环： sniper snipe-flow --live --loop
echo   离线判定： sniper snipe-flow --image assets\reference\buy_dialog_1365x768.png
echo.
cmd /k