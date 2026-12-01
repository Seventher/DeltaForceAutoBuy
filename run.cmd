@echo off
rem 普通方式运行 sniper（不需要管理员权限的场景：doctor / windows / overlay / calibrate / snipe-flow --image）
rem 用法：双击本文件，或在本目录执行  run.cmd doctor
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "SNIPER=%~dp0.venv\Scripts\sniper.exe"

if not exist "%SNIPER%" (
    echo [ERROR] 未找到 %SNIPER%
    echo 请先在本目录执行：
    echo     uv venv --python 3.11 .venv
    echo     uv pip install -e ".[dev]"
    pause
    exit /b 1
)

if "%~1"=="" (
    echo.
    echo   三角洲行动 交易行自动化 - 可用命令
    echo   ---------------------------------------------------------------
    echo   doctor                环境自检（依赖/权限/抓屏/布局）
    echo   windows --all         列出窗口
    echo   capture-test          抓屏延迟与黑帧测试
    echo   overlay --cards       实时查看 ROI 是否贴合
    echo   calibrate --live      交互式标定 ROI
    echo   record --fps 10       录制帧序列（F9 标记 / F12 停止）
    echo   input-probe --i-understand   探测游戏接受哪种点击
    echo   snipe-flow            两段式主流程（默认 dry-run，不点任何东西）
    echo   snipe-flow --image assets\reference\balance_banner_1365x768.png   离线判定余额不足
    echo   snipe-flow --image assets\reference\buy_dialog_1365x768.png --burst   离线模拟连点
    echo   ocr-check --image assets\reference\buy_dialog_1365x768.png --roi dialog_countdown   验证倒计时识别
    echo.
    echo   真实点击需要管理员权限，请用 admin-terminal.cmd
    echo   真实连点： sniper snipe-flow --live --burst
    echo   刷新循环： sniper snipe-flow --live --loop
    echo.
    pause
    exit /b 0
)

"%SNIPER%" %*
exit /b %errorlevel%
