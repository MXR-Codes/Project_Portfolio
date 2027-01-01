@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  Skill Atlas 本地爬取服务
echo  启动后打开: http://127.0.0.1:8765/
echo ============================================
python server.py 8765
pause
