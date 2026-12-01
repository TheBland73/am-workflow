@echo off
rem AM-Workflow - double-click entry. All real logic lives in tools\am.mjs.
rem Keep everything above "chcp" ASCII-only: cmd parses the file with the active code page.
chcp 65001 >nul 2>&1
setlocal EnableExtensions
cd /d "%~dp0"
title AM-Workflow

where node >nul 2>&1
if errorlevel 1 goto no_node

echo.
node "%~dp0tools\am.mjs" start %*
set "AM_CODE=%ERRORLEVEL%"

if "%AM_CODE%"=="0" goto ok
if "%AM_CODE%"=="3" goto pending

echo.
echo [x] 启动失败（退出码 %AM_CODE%）。
echo     日志目录：%~dp0logs
echo     失败原因：%~dp0logs\last-error.txt
echo.
pause
exit /b %AM_CODE%

:ok
rem 服务是 detached 的，关掉这个窗口不影响运行；停 5 秒让人看清地址。
rem 用 ping 而不是 timeout：timeout 在 stdin 被重定向时会直接报错退出。
ping -n 6 127.0.0.1 >nul 2>&1
exit /b 0

:pending
echo.
echo [!] 另一个启动流程还没结束。可以直接打开 http://127.0.0.1:8099/ 看启动进度。
echo.
pause
exit /b 3

:no_node
echo [x] 没找到 Node.js。请先安装 Node.js 18 或更新版本：https://nodejs.org/
echo.
pause
exit /b 127
