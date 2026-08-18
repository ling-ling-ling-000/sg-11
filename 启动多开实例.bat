@echo off
chcp 65001 >nul
rem ============================================
rem  多开导出实例启动脚本（2026-08-14）
rem  每个实例 = 独立端口 + 独立账号（headless 独立浏览器并行导出）
rem  用法：改下面的账号名/端口，双击本脚本
rem  ⚠️ 每个账号必须已有登录态文件（storage/auth_账号名.json）
rem ============================================
echo.
echo 启动多开实例（每实例绑定一个账号，并行导出）
echo.
echo 实例1: 端口 8005 → 账号：默认
echo 实例2: 端口 8006 → 账号：小月亮（示例，请改成您要用的账号）
echo.
start "导出-8005-默认" cmd /k "cd /d %~dp0 && python server_app.py 8005 默认"
start "导出-8006-小月亮" cmd /k "cd /d %~dp0 && python server_app.py 8006 小月亮"
echo.
echo 已启动，请稍候分别访问:
echo   http://127.0.0.1:8005
echo   http://127.0.0.1:8006
echo.
echo 如需更多账号：复制下面一行，改成账号名和端口后手动运行
echo   python server_app.py 8007 账号名
pause
