@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title SituationEditor Server

set "EDITOR_PORT=8861"
set /a EDITOR_PORT_END=%EDITOR_PORT%+10

for /l %%P in (%EDITOR_PORT%,1,%EDITOR_PORT_END%) do (
    set "CHECK_PID="
    for /f "usebackq tokens=*" %%I in (`powershell -NoProfile -Command "(Get-NetTCPConnection -LocalPort %%P -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess)"`) do set "CHECK_PID=%%I"
    if defined CHECK_PID (
        echo ポート %%P は既に PID !CHECK_PID! が使用中です。
        set /p KILL_ANSWER="このプロセスを強制終了しますか? (y/n): "
        if /i "!KILL_ANSWER!"=="y" (
            powershell -NoProfile -Command "Stop-Process -Id !CHECK_PID! -Force -ErrorAction SilentlyContinue"
            echo PID !CHECK_PID! を終了しました。
        ) else (
            echo ポート %%P はそのままにします。
        )
    )
)

rem GUI の「再起動」ボタンはサーバーを終了コード 3 で抜けるので、同じウィンドウで起動し直す
set "SITUATION_EDITOR_LAUNCHER=1"
set "RESTART_ARG="
:run
python server.py %RESTART_ARG%
if "%ERRORLEVEL%"=="3" (
    set "RESTART_ARG=--restarted"
    echo.
    echo ==== 再起動 ====
    goto run
)
pause