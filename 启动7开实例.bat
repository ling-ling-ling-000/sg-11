@echo off
chcp 65001 >nul
rem ============================================
rem  7账号多开采集实例启动脚本（2026-08-14）
rem  8007~8013 各绑定 上官-1 ~ 上官-7
rem  全部用 headless 独立浏览器并行导出
rem  ⚠️ 每个账号必须已有登录态文件（storage/auth_账号名.json）
rem ============================================
echo.
echo 启动 7 账号多开实例（每实例绑定一个账号，并行导出）
echo.

start "导出-8007-上官-1" cmd /k "cd /d %~dp0 && python server_app.py 8007 上官-1"
start "导出-8008-上官-2" cmd /k "cd /d %~dp0 && python server_app.py 8008 上官-2"
start "导出-8009-上官-3" cmd /k "cd /d %~dp0 && python server_app.py 8009 上官-3"
start "导出-8010-上官-4" cmd /k "cd /d %~dp0 && python server_app.py 8010 上官-4"
start "导出-8011-上官-5" cmd /k "cd /d %~dp0 && python server_app.py 8011 上官-5"
start "导出-8012-上官-6" cmd /k "cd /d %~dp0 && python server_app.py 8012 上官-6"
start "导出-8013-上官-7" cmd /k "cd /d %~dp0 && python server_app.py 8013 上官-7"

echo.
echo 已启动，请稍候分别访问:
echo   http://127.0.0.1:8007  (上官-1)
echo   http://127.0.0.1:8008  (上官-2)
echo   http://127.0.0.1:8009  (上官-3)
echo   http://127.0.0.1:8010  (上官-4)
echo   http://127.0.0.1:8011  (上官-5)
echo   http://127.0.0.1:8012  (上官-6)
echo   http://127.0.0.1:8013  (上官-7)
echo.
echo 统一控制台: http://127.0.0.1:8005/unified
echo.
pause
