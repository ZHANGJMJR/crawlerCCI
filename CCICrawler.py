"""下载 sxcoal CCI 数据并写入 MySQL。

敏感信息请通过环境变量或 config.txt 提供，切勿写入源代码或提交到仓库。
config.txt 示例：
TARGET_URL=https://www.sxcoal.com/data/detail/FW2707R
SXCOAL_USER=your_user
SXCOAL_PASS=your_password
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=your_user
DB_PASSWORD=your_password
DB_NAME=coal_db
"""

import logging
import os
import socket
import subprocess
import sys
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import urlsplit

import pandas as pd
import pymysql
from playwright.sync_api import Browser, Playwright, TimeoutError as PlaywrightTimeoutError, sync_playwright


BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DOWNLOAD_DIR = BASE_DIR / "downloads"
LOG_DIR = BASE_DIR / "logs"
TRACE_DIR = BASE_DIR / "traces"
CHROME_PROFILE_DIR = BASE_DIR / "chrome-profile"  # 仅本程序使用，不能指向日常 Chrome 配置目录
CONFIG_FILE = BASE_DIR / "config.txt"
for directory in (DOWNLOAD_DIR, LOG_DIR, TRACE_DIR, CHROME_PROFILE_DIR):
    directory.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("CCICrawler")
logger.setLevel(logging.INFO)
logger.handlers.clear()
logger.propagate = False
formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
file_handler = TimedRotatingFileHandler(LOG_DIR / "cci_crawler.log", when="midnight", backupCount=30, encoding="utf-8", delay=True)
file_handler.setFormatter(formatter)
console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
logger.addHandler(file_handler)
logger.addHandler(console_handler)


def read_config() -> Dict[str, str]:
    """读取简单 KEY=VALUE 配置；环境变量具有更高优先级。"""
    values: Dict[str, str] = {}
    if CONFIG_FILE.exists():
        for raw_line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


CONFIG = read_config()


def setting(name: str, default: Optional[str] = None, required: bool = False) -> str:
    value = os.environ.get(name) or CONFIG.get(name) or default
    if required and not value:
        raise RuntimeError(f"缺少配置 {name}：请设置环境变量或在 {CONFIG_FILE.name} 中配置。")
    return value or ""


TARGET_URL = setting("TARGET_URL", "https://www.sxcoal.com/data/detail/FW2707R")
# 默认在目标站点的同一域名登录。不要再默认登录 en.sxcoal.com 后跳转 www.sxcoal.com，
# 因为网站若使用 Host-Only Cookie，登录态不会跨子域名共享。
_target_parts = urlsplit(TARGET_URL)
LOGIN_URL = setting("LOGIN_URL", f"{_target_parts.scheme}://{_target_parts.netloc}/")


def get_db_config() -> Dict[str, object]:
    """延迟验证数据库密钥，便于脚本被导入、测试或打包。"""
    return {
        "host": setting("DB_HOST", "127.0.0.1"),
        "port": int(setting("DB_PORT", "3306")),
        "user": setting("DB_USER", required=True),
        "password": setting("DB_PASSWORD", required=True),
        "database": setting("DB_NAME", "coal_db"),
        "charset": "utf8mb4",
        "autocommit": False,
        "connect_timeout": 10,
        "read_timeout": 30,
        "write_timeout": 30,
    }


def get_system_chrome_path() -> Path:
    candidates = (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("未找到 Google Chrome；可安装 Chrome 或调整 get_system_chrome_path()。")


def free_local_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def connect_owned_chrome(playwright: Playwright) -> Tuple[Browser, subprocess.Popen]:
    """启动一个专属 Chrome 并连接；绝不关闭用户已经打开的 Chrome。"""
    port = free_local_port()
    command = [
        str(get_system_chrome_path()), f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={CHROME_PROFILE_DIR}", "--no-first-run", "--no-default-browser-check", "--window-size=1366,768",
    ]
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, startupinfo=startupinfo)
    endpoint = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 20
    last_error: Optional[Exception] = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Chrome 启动失败，退出码：{process.returncode}")
        try:
            browser = playwright.chromium.connect_over_cdp(endpoint, timeout=3_000)
            logger.info("已连接到本程序启动的 Chrome。")
            return browser, process
        except Exception as exc:  # CDP 尚未就绪
            last_error = exc
            time.sleep(0.5)
    process.terminate()
    raise RuntimeError("等待 Chrome 调试接口超时。") from last_error


def stop_process(process: Optional[subprocess.Popen]) -> None:
    if not process or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def build_download_filepath(suggested_filename: str) -> Path:
    extension = Path(suggested_filename).suffix.lower()
    if extension not in {".xlsx", ".xls"}:
        extension = ".xlsx"
    return DOWNLOAD_DIR / f"CCI_{datetime.now():%Y%m%d_%H%M%S_%f}{extension}"


def download_cci() -> Path:
    browser: Optional[Browser] = None
    process: Optional[subprocess.Popen] = None
    context = None
    trace_path = TRACE_DIR / f"trace_{datetime.now():%Y%m%d_%H%M%S}.zip"
    try:
        with sync_playwright() as playwright:
            # Trace 必须在 Playwright 仍然运行时停止，否则异常时的诊断文件可能损坏。
            try:
                browser, process = connect_owned_chrome(playwright)
                context = browser.contexts[0]
                context.set_default_timeout(30_000)
                context.tracing.start(screenshots=True, snapshots=True, sources=True)
                page = context.new_page()
                login_host = urlsplit(LOGIN_URL).hostname
                target_host = urlsplit(TARGET_URL).hostname
                if login_host != target_host:
                    logger.warning(
                        "LOGIN_URL (%s) 与 TARGET_URL (%s) 域名不同；若 Cookie 不是 .sxcoal.com 域，"
                        "跳转后会丢失登录态。建议把 LOGIN_URL 改为目标站点同一域名。",
                        login_host, target_host,
                    )
                page.goto(LOGIN_URL, wait_until="domcontentloaded")

                # www.sxcoal.com 的中文站登录流程（定位器依据录制操作）。
                # 已登录时登录弹窗不会出现，超时后继续使用持久化会话。
                try:
                    page.get_by_text("登录/注册", exact=True).click(timeout=5_000)
                    user = setting("SXCOAL_USER", required=True)
                    password = setting("SXCOAL_PASS", required=True)
                    page.get_by_role("textbox", name="输入用户名").fill(user)
                    page.get_by_role("textbox", name="输入密码").fill(password)
                    page.get_by_role("button", name="登录", exact=True).click()
                    try:
                        page.wait_for_load_state("networkidle", timeout=10_000)
                    except PlaywrightTimeoutError:
                        pass  # 单页应用持续请求时，登录提交本身仍可继续。
                    logger.info("登录已提交。")
                except PlaywrightTimeoutError:
                    logger.info("未出现登录入口，继续使用现有登录会话。")

                page.goto(TARGET_URL, wait_until="domcontentloaded")
                matching_cookies = context.cookies([TARGET_URL])
                logger.info(
                    "目标域 %s 可用 Cookie：%s",
                    target_host,
                    ", ".join(f"{item['name']}@{item['domain']}" for item in matching_cookies) or "无",
                )
                with page.expect_download(timeout=30_000) as download_info:
                    page.get_by_role("button", name="下载", exact=True).click()
                download = download_info.value
                destination = build_download_filepath(download.suggested_filename)
                temporary = destination.with_suffix(destination.suffix + ".part")
                download.save_as(temporary)
                if temporary.stat().st_size == 0:
                    raise ValueError("下载文件为空。")
                temporary.replace(destination)
                logger.info("文件下载完成：%s", destination)
                return destination
            finally:
                if context:
                    try:
                        context.tracing.stop(path=trace_path)
                        logger.info("操作追踪已保存：%s", trace_path)
                    except Exception:
                        logger.warning("保存 Trace 失败", exc_info=True)
                if browser:
                    try:
                        browser.close()
                    except Exception:
                        logger.warning("断开 Chrome 连接失败", exc_info=True)
    finally:
        stop_process(process)


def get_last_week_range(today: date) -> Tuple[date, date]:
    last_monday = today - timedelta(days=today.weekday() + 7)
    return last_monday, last_monday + timedelta(days=6)


def load_detail_rows(excel_path: Path) -> pd.DataFrame:
    if not excel_path.is_file() or excel_path.stat().st_size == 0:
        raise ValueError(f"无效下载文件：{excel_path}")
    raw = pd.read_excel(excel_path, skiprows=8, header=None)
    if raw.shape[1] < 5:
        raise ValueError(f"Excel 列数不足 5 列（实际 {raw.shape[1]}），网站格式可能已变化。")
    df = raw.iloc[:, :5].copy()
    df.columns = ["trade_date", "price_rmb", "price_usd", "mom_rmb", "mom_usd"]
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce").dt.date
    for column in ("price_rmb", "price_usd", "mom_rmb", "mom_usd"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    # 只保留真正的数据行，不再假设并删除“最后两行”。
    df = df.dropna(subset=["trade_date", "price_rmb", "price_usd"]).copy()
    if df.empty:
        raise ValueError("Excel 中没有可入库的有效行情行。")
    df["import_date"] = date.today()
    return df


def save_excel_to_mysql(excel_path: Path) -> None:
    df = load_detail_rows(excel_path)
    values = [tuple(None if pd.isna(value) else value for value in row) for row in df.itertuples(index=False, name=None)]
    sql_detail = """
        INSERT INTO cci_detail (trade_date, price_rmb, price_usd, mom_rmb, mom_usd, import_date)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE price_rmb=VALUES(price_rmb), price_usd=VALUES(price_usd),
            mom_rmb=VALUES(mom_rmb), mom_usd=VALUES(mom_usd), import_date=VALUES(import_date)
    """
    sql_average = """SELECT AVG(price_rmb), COUNT(*), MIN(trade_date), MAX(trade_date)
        FROM cci_detail WHERE trade_date BETWEEN %s AND %s AND price_rmb IS NOT NULL"""
    sql_summary = "INSERT INTO cci_sum (priceavg, datafile) VALUES (%s, %s)"
    import_date = date.today()
    start_week, end_week = get_last_week_range(import_date)
    try:
        with pymysql.connect(**get_db_config()) as conn:
            with conn.cursor() as cursor:
                cursor.executemany(sql_detail, values)
                cursor.execute(sql_average, (start_week, end_week))
                average, count, min_date, max_date = cursor.fetchone()
                if not count:
                    logger.warning("上周 %s ~ %s 无有效数据，均价置为 0。", start_week, end_week)
                    average = 0
                else:
                    logger.info("周均价 %.2f，%d 条，日期 %s ~ %s", float(average), count, min_date, max_date)
                with excel_path.open("rb") as file:
                    cursor.execute(sql_summary, (average, file.read()))
            conn.commit()
    except Exception:
        logger.error("数据库事务失败，已回滚。", exc_info=True)
        raise
    logger.info("Excel 数据入库完成，共 %d 行。", len(values))


def run_once() -> None:
    logger.info("CCICrawler 启动，工作目录：%s", BASE_DIR)
    file_path = download_cci()
    save_excel_to_mysql(file_path)
    logger.info("本次抓取及入库完成。")


if __name__ == "__main__":
    try:
        run_once()
    except Exception:
        logger.error("CCICrawler 执行失败", exc_info=True)
        raise SystemExit(1)