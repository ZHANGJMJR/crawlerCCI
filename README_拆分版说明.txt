# CCI 拆分版：两个 EXE

## 1. 程序拆分

本方案拆成两个独立程序：

### CCICrawler.exe
只负责：
- 登录 sxcoal
- 下载 CCI Excel
- 解析 Excel
- 写入 MySQL
- 计算上周周均价
- 执行完成后自动退出

由 Windows 计划任务按时间启动，例如每天：
- 01:05
- 03:05
- 17:05

### CCIWebServer.exe
只负责：
- 常驻提供 Web 下载服务
- 用户访问 /getlatestcci 下载最新 Excel

这个程序不依赖 Playwright，因此不会受 Playwright 临时目录影响。

## 2. 推荐目录结构

强烈建议两个 EXE 共用同一个发布目录：

D:\CCI\
├─ CCICrawler.exe
├─ CCIWebServer.exe
├─ ms-playwright\
├─ config.txt
├─ downloads\
├─ logs\
└─ videos\

这样：
- CCICrawler 下载的文件放入 D:\CCI\downloads
- CCIWebServer 从同一个 D:\CCI\downloads 提供下载

## 3. Windows 计划任务

### CCIWebServer
建议设置为“开机启动”或手工启动一次长期运行。

程序/脚本：
D:\CCI\CCIWebServer.exe

起始于：
D:\CCI

### CCICrawler
建议创建多个计划任务：

任务1：每天 01:05
程序/脚本：
D:\CCI\CCICrawler.exe
起始于：
D:\CCI

任务2：每天 03:05
程序/脚本：
D:\CCI\CCICrawler.exe
起始于：
D:\CCI

任务3：每天 17:05
程序/脚本：
D:\CCI\CCICrawler.exe
起始于：
D:\CCI

## 4. 周均价修正说明

周均价已经改为：

SELECT AVG(price_rmb), COUNT(*)
FROM cci_detail
WHERE trade_date BETWEEN 上周一 AND 上周日
  AND price_rmb IS NOT NULL

也就是说数据库 AVG 会根据实际数据条数平均。

例如：
- 正常一周 5 条数据，除以 5
- 五一假期某周只有 4 条数据，除以 4
- 如果某周只有 3 条数据，除以 3

不会固定除以 5。

日志里会输出实际参与平均的数据条数：

实际数据条数=4，均价=xxxx.xx

## 5. 打包命令

推荐 onedir：

# 不使用pyinstaller --noconfirm --clean --onefile --console --name CCICrawler CCICrawler.py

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
--name CCICrawler ^
CCICrawler.py


pyinstaller --noconfirm --clean --onefile --console --name CCIWebServer CCIWebServer.py

然后把两个 dist 目录里的 exe 复制到同一个 D:\CCI\ 目录。

## 6. Playwright 注意事项

只有 CCICrawler 需要 ms-playwright。

确保：
D:\CCI\ms-playwright\chromium-xxxx\chrome-win\chrome.exe

存在。

建议设置环境变量：

PLAYWRIGHT_BROWSERS_PATH=D:\CCI\ms-playwright

但代码会优先查找 EXE 同级目录下的 ms-playwright。
