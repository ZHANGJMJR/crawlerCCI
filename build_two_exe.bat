@echo off
chcp 65001 >nul
setlocal

echo [1/4] 清理旧构建...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [2/4] 打包 CCICrawler...
pyinstaller --onefile --windowed ^
--add-binary "%LOCALAPPDATA%\ms-playwright\*;ms-playwright" ^
--hidden-import=flask ^
--hidden-import=waitress ^
--hidden-import=waitress.server ^
--hidden-import=pymysql ^
--hidden-import=pandas ^
--hidden-import=playwright ^
--hidden-import=playwright.sync_api ^
--hidden-import=apscheduler ^
--hidden-import=cryptography ^
--collect-all=playwright ^
--collect-all=cryptography ^
--collect-all=waitress ^
--clean ^
--name CCICrawlerB ^
CCICrawlerB.py

if errorlevel 1 (
    echo CCICrawler 打包失败
    pause
    exit /b 1
)

echo [3/4] 打包 CCIWebServer...
pyinstaller --noconfirm --clean --onefile --console --name CCIWebServer CCIWebServer.py
if errorlevel 1 (
    echo CCIWebServer 打包失败
    pause
    exit /b 1
)

echo [4/4] 完成。
echo 请把两个 EXE 和依赖文件合并到同一个 D:\CCI 目录。
pause



pyinstaller --onefile --windowed ^
--add-binary "%LOCALAPPDATA%\ms-playwright\*;ms-playwright" ^
--hidden-import=flask ^
--hidden-import=waitress ^
--hidden-import=waitress.server ^
--hidden-import=pymysql ^
--hidden-import=pandas ^
--hidden-import=playwright ^
--hidden-import=playwright.sync_api ^
--hidden-import=apscheduler ^
--hidden-import=cryptography ^
--collect-all=playwright ^
--collect-all=cryptography ^
--collect-all=waitress ^
--clean ^
--name CCICrawlerB ^
CCICrawlerB.py