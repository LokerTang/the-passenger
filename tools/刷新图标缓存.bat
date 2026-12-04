@echo off
chcp 936 >nul
echo 正在重建 Windows 图标缓存……
taskkill /f /im explorer.exe >nul 2>&1
timeout /t 1 >nul
del /a /q "%LOCALAPPDATA%\Microsoft\Windows\Explorer\iconcache*.db" >nul 2>&1
del /a /q "%LOCALAPPDATA%\IconCache.db" >nul 2>&1
del /a /q "%LOCALAPPDATA%\Microsoft\Windows\Explorer\thumbcache*.db" >nul 2>&1
start explorer.exe
echo 完成。桌面和任务栏会闪一下，属正常现象。
timeout /t 3 >nul
