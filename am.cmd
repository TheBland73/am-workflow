@echo off
rem AM-Workflow launcher - thin wrapper around tools\am.mjs
rem Usage: am start | stop | restart | status | open | logs <name>
chcp 65001 >nul 2>&1
node "%~dp0tools\am.mjs" %*
