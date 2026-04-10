%LOCALAPPDATA%\ms-playwright\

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
--name CCIServer ^
crawlercci.py









pyinstaller --onefile --windowed ^
--add-binary "%LOCALAPPDATA%\ms-playwright\*;ms-playwright" ^
--hidden-import=flask ^
--hidden-import=pymysql ^
--hidden-import=pandas ^
--hidden-import=playwright ^
--hidden-import=playwright.sync_api ^
--hidden-import=apscheduler ^
--hidden-import=cryptography ^
--collect-all=playwright ^
--collect-all=pycryptodome ^
--collect-all=cryptography ^
--clean ^
--name CCIServer ^
crawlercci.py