import sys
import os
import logging
from logging.handlers import TimedRotatingFileHandler
import threading
import traceback
from datetime import datetime, timedelta, date
from pathlib import Path

import pandas as pd
import pymysql
from flask import Flask, send_from_directory
from waitress import serve
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger


# ==========================================
# 基础目录
# ==========================================
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    MEIPASS_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    MEIPASS_DIR = BASE_DIR

DOWNLOAD_DIR = BASE_DIR / "downloads"
LOG_DIR = BASE_DIR / "logs"
VIDEO_DIR = BASE_DIR / "videos"
CONFIG_FILE = BASE_DIR / "config.txt"
CRON_FILE = BASE_DIR / "cron.txt"

for p in [DOWNLOAD_DIR, LOG_DIR, VIDEO_DIR]:
    p.mkdir(parents=True, exist_ok=True)

# 保证计划任务下相对路径稳定
os.chdir(str(BASE_DIR))

# ==========================================
# Playwright 运行时处理
# ==========================================
def setup_playwright_env():
    """
    兼容：
    1) 普通 Python 环境
    2) PyInstaller 打包环境
    3) 将 ms-playwright 放在程序目录或 _MEIPASS 目录
    """
    candidates = [
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
        str(BASE_DIR / "ms-playwright"),
        str(MEIPASS_DIR / "ms-playwright"),
    ]

    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = candidate
            return candidate
    return None


def find_chromium_executable():
    """
    尝试显式找到 Chromium，可减少 Windows 计划任务/EXE 场景下的偶发找不到文件问题。
    """
    search_roots = []
    env_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if env_root:
        search_roots.append(Path(env_root))
    search_roots.extend([BASE_DIR / "ms-playwright", MEIPASS_DIR / "ms-playwright"])

    patterns = [
        "chromium-*/chrome-win/chrome.exe",
        "chromium-*/chrome-win/chrome",
        "chromium-*/chrome-linux/chrome",
        "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    ]

    for root in search_roots:
        if not root.exists():
            continue
        for pattern in patterns:
            matches = list(root.glob(pattern))
            if matches:
                return str(matches[0])

    return None


# ==========================================
# 日志初始化
# ==========================================
logger = logging.getLogger("crawlercci")
logger.setLevel(logging.INFO)
logger.handlers.clear()
logger.propagate = False

formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

file_handler = TimedRotatingFileHandler(
    filename=str(LOG_DIR / "cci.log"),
    when="midnight",
    interval=1,
    backupCount=30,
    encoding="utf-8",
    delay=True,
)
file_handler.setFormatter(formatter)
logger.addHandler(file_handler)

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
logger.addHandler(console_handler)

logging.getLogger("werkzeug").setLevel(logging.ERROR)
logging.getLogger("waitress").setLevel(logging.INFO)


# ==========================================
# 配置
# ==========================================
def load_config():
    default_url = "https://www.sxcoal.com/data/detail/FW2707R"
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("TARGET_URL="):
                        url = line.split("=", 1)[1].strip()
                        if url:
                            logger.info(f"✅ 已加载配置 URL: {url}")
                            return url
        logger.warning("⚠️ config.txt 不存在或未配置 TARGET_URL，使用默认 URL")
    except Exception:
        logger.warning("⚠️ 读取 config.txt 失败，使用默认 URL", exc_info=True)
    return default_url


def load_cron():
    default_cron = "0 1,3,17 * * *"
    try:
        if CRON_FILE.exists():
            cron = CRON_FILE.read_text(encoding="utf-8").strip()
            if cron:
                logger.info(f"✅ 加载定时任务：{cron}")
                return cron
        logger.warning(f"⚠️ cron.txt 不存在或为空，使用默认表达式：{default_cron}")
    except Exception:
        logger.warning("⚠️ 读取 cron.txt 失败，使用默认表达式", exc_info=True)
    return default_cron


TARGET_URL = load_config()
CRON_EXPRESSION = load_cron()
PLAYWRIGHT_BROWSER_ROOT = setup_playwright_env()

logger.info("=" * 60)
logger.info(f"程序启动！BASE_DIR = {BASE_DIR}")
logger.info(f"DOWNLOAD_DIR = {DOWNLOAD_DIR}")
logger.info(f"VIDEO_DIR    = {VIDEO_DIR}")
logger.info(f"CONFIG_FILE  = {CONFIG_FILE}")
logger.info(f"CRON_FILE    = {CRON_FILE}")
logger.info(f"PLAYWRIGHT_BROWSERS_PATH = {os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '')}")
logger.info("=" * 60)

# ==========================================
# 账号 / 数据库
# ==========================================
SXCOAL_USER = "IMSGE2021"
SXCOAL_PASS = "NGB2021"

DB_CONFIG = {
    "host": "localhost",
    "port": 3306,
    "user": "root",
    "password": "rootroot",
    "database": "coal_db",
    "charset": "utf8mb4",
    "autocommit": False,
}


# ==========================================
# 工具函数
# ==========================================
RUN_LOCK = threading.Lock()


def get_last_week_range(today: date):
    last_monday = today - timedelta(days=today.weekday() + 7)
    last_sunday = last_monday + timedelta(days=6)
    return last_monday, last_sunday


def get_db_connection():
    return pymysql.connect(**DB_CONFIG)


def get_latest_xlsx_file():
    files = [f for f in DOWNLOAD_DIR.iterdir() if f.is_file() and f.suffix.lower() == ".xlsx"]
    if not files:
        return None
    return max(files, key=lambda x: x.stat().st_mtime)


def save_excel_to_mysql(excel_path: str):
    logger.info(f"开始解析 Excel：{excel_path}")

    df = pd.read_excel(excel_path, skiprows=8, header=None)
    if df.empty:
        raise ValueError("Excel 内容为空，无法入库。")

    df = df.iloc[:, 0:5].copy()
    if df.shape[1] < 5:
        raise ValueError("Excel 列数不足 5 列，格式可能已变化。")

    df.columns = ["trade_date", "price_rmb", "price_usd", "mom_rmb", "mom_usd"]
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce").dt.date
    df["price_rmb"] = pd.to_numeric(df["price_rmb"], errors="coerce")
    df["price_usd"] = pd.to_numeric(df["price_usd"], errors="coerce")
    df["mom_rmb"] = pd.to_numeric(df["mom_rmb"], errors="coerce")
    df["mom_usd"] = pd.to_numeric(df["mom_usd"], errors="coerce")

    df = df.dropna(subset=["trade_date", "price_rmb", "price_usd"])

    # 你的原规则：去掉最后两行
    if len(df) > 2:
        df = df.iloc[:-2].copy()

    if df.empty:
        raise ValueError("清洗后无有效数据，未执行入库。")

    import_date = datetime.today().date()
    df["import_date"] = import_date

    insert_detail_sql = """
        INSERT INTO cci_detail
        (trade_date, price_rmb, price_usd, mom_rmb, mom_usd, import_date)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            price_rmb = VALUES(price_rmb),
            price_usd = VALUES(price_usd),
            mom_rmb   = VALUES(mom_rmb),
            mom_usd   = VALUES(mom_usd),
            import_date = VALUES(import_date)
    """

    insert_sum_sql = """
        INSERT INTO cci_sum (priceavg, datafile)
        VALUES (%s, %s)
    """

    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            for row in df.itertuples(index=False):
                cursor.execute(insert_detail_sql, tuple(row))

            start, end = get_last_week_range(import_date)
            cursor.execute(
                "SELECT AVG(price_rmb) FROM cci_detail WHERE trade_date BETWEEN %s AND %s",
                (start, end),
            )
            avg = cursor.fetchone()[0] or 0

            with open(excel_path, "rb") as f:
                blob = f.read()

            cursor.execute(insert_sum_sql, (avg, blob))
        conn.commit()

    logger.info(f"✅ 入库成功，均价 = {avg:.2f}")


def build_download_filepath(download):
    suggested_name = getattr(download, "suggested_filename", "") or ""
    ext = Path(suggested_name).suffix or ".xlsx"
    filename = f"CCI_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
    return str(DOWNLOAD_DIR / filename)


def launch_browser(p):
    executable_path = find_chromium_executable()

    launch_kwargs = {
        "headless": True,   # 定时任务建议无头，稳定性更好
        "args": [
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
        ],
        "timeout": 60000,
    }

    if executable_path:
        launch_kwargs["executable_path"] = executable_path
        logger.info(f"✅ 使用显式 Chromium 路径：{executable_path}")
    else:
        logger.warning("⚠️ 未找到显式 Chromium 路径，将使用 Playwright 默认浏览器路径")

    return p.chromium.launch(**launch_kwargs)


def login_and_download():
    """
    登录并下载，返回下载文件完整路径。
    """
    with sync_playwright() as p:
        browser = None
        context = None
        try:
            browser = launch_browser(p)
            context = browser.new_context(
                accept_downloads=True,
                record_video_dir=str(VIDEO_DIR),
                record_video_size={"width": 1280, "height": 720},
            )
            page = context.new_page()
            page.set_default_timeout(30000)

            logger.info("✅ Playwright 浏览器已启动")
            page.goto("https://www.sxcoal.com/en", wait_until="domcontentloaded")

            page.get_by_text("Sign in", exact=True).click()
            page.wait_for_selector("input[placeholder*='Enter user']")

            page.get_by_placeholder("Enter user name / e-mail start").fill(SXCOAL_USER)
            page.get_by_placeholder("Password").fill(SXCOAL_PASS)
            page.get_by_role("button", name="Login").click()

            # 登录成功后跳转目标页
            page.wait_for_timeout(3000)
            logger.info("✅ 登录动作已提交")

            page.goto(TARGET_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            with page.expect_download(timeout=30000) as download_info:
                page.locator("button[title='下载数据表']").click()

            download = download_info.value
            filepath = build_download_filepath(download)
            download.save_as(filepath)
            logger.info(f"✅ 文件下载完成：{filepath}")
            return filepath

        except PlaywrightTimeoutError:
            logger.error("❌ 页面操作超时", exc_info=True)
            raise
        finally:
            try:
                if context:
                    context.close()
            except Exception:
                logger.warning("关闭 browser context 失败", exc_info=True)

            try:
                if browser:
                    browser.close()
            except Exception:
                logger.warning("关闭 browser 失败", exc_info=True)


# ==========================================
# 主抓取流程
# ==========================================
def main():
    """
    只做一件事：下载并入库。
    不再粗暴 taskkill 外部进程，避免把运行环境杀坏。
    """
    if not RUN_LOCK.acquire(blocking=False):
        logger.warning("⚠️ 上一轮任务仍在执行，本轮跳过。")
        return

    logger.info("===== 开始抓取 CCI 数据 =====")
    try:
        filepath = login_and_download()
        save_excel_to_mysql(filepath)
        logger.info("===== CCI 抓取全部完成 =====")
    except FileNotFoundError as e:
        logger.error("❌ Playwright 运行时文件缺失或路径不可用。", exc_info=True)
        logger.error(
            "请重点检查：\n"
            "1) Playwright 浏览器是否已正确安装/打包；\n"
            "2) ms-playwright 目录是否跟随 EXE 发布；\n"
            "3) Windows 计划任务是否使用了正确的程序目录。\n"
        )
        raise
    except Exception:
        logger.error("❌ 主流程执行失败", exc_info=True)
        raise
    finally:
        RUN_LOCK.release()


# ==========================================
# 定时任务
# ==========================================
def safe_job():
    try:
        main()
        now = datetime.now()
        if now.hour >= 17:
            logger.info("✅ 17点任务完成，今日抓取结束，Web 服务持续运行")
    except Exception:
        logger.error("定时任务异常：\n" + traceback.format_exc())


# ==========================================
# Flask 下载接口
# ==========================================
app = Flask(__name__)


@app.route("/getlatestcci")
def getlatestcci():
    logger.info("【HTTP】访问 /getlatestcci 接口")
    latest_file = get_latest_xlsx_file()
    if not latest_file:
        return "暂无文件", 404
    return send_from_directory(str(DOWNLOAD_DIR), latest_file.name, as_attachment=True)


def run_server():
    logger.info("✅ WSGI 服务启动：http://127.0.0.1:8899/getlatestcci")
    serve(app, host="0.0.0.0", port=8899, threads=10)


# ==========================================
# 启动
# ==========================================
if __name__ == "__main__":
    # 先启动下载服务
    threading.Thread(target=run_server, daemon=True).start()

    # 启动时先执行一次，但失败不影响后续定时继续跑
    try:
        main()
    except Exception:
        logger.error("启动时首次执行失败，但程序继续运行，等待后续定时任务。", exc_info=True)

    scheduler = BlockingScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        safe_job,
        CronTrigger.from_crontab(CRON_EXPRESSION),
        max_instances=1,
        coalesce=True,
    )

    logger.info("✅ 服务全部启动完成")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("程序退出")