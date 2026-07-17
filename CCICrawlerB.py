import sys
import os
import logging
from logging.handlers import TimedRotatingFileHandler
from datetime import datetime, timedelta, date
from pathlib import Path

import pandas as pd
import pymysql
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError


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

for p in [DOWNLOAD_DIR, LOG_DIR, VIDEO_DIR]:
    p.mkdir(parents=True, exist_ok=True)

os.chdir(str(BASE_DIR))


# ==========================================
# 日志
# ==========================================
logger = logging.getLogger("CCICrawler")
logger.setLevel(logging.INFO)
logger.handlers.clear()
logger.propagate = False

formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

file_handler = TimedRotatingFileHandler(
    filename=str(LOG_DIR / "cci_crawler.log"),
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


# ==========================================
# 配置
# ==========================================
SXCOAL_USER = ""
SXCOAL_PASS = ""

DB_CONFIG = {
    "host": "localhost",
    "port": 3306,
    "user": "root",
    "password": "rootroot",
    "database": "coal_db",
    "charset": "utf8mb4",
    "autocommit": False,
}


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


TARGET_URL = load_config()


def load_config_setting(name: str, required: bool = False) -> str:
    """环境变量优先，其次读取 config.txt 中的 KEY=VALUE。"""
    value = os.environ.get(name, "").strip()
    if not value and CONFIG_FILE.exists():
        try:
            for raw_line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if line.startswith(f"{name}="):
                    value = line.split("=", 1)[1].strip()
                    break
        except OSError:
            logger.warning("读取 %s 失败", CONFIG_FILE, exc_info=True)
    if required and not value:
        raise RuntimeError(f"缺少 {name}：请在 config.txt 或环境变量中配置。")
    return value


# ==========================================
# Playwright 路径
# ==========================================
def setup_playwright_env():
    candidates = [
        str(BASE_DIR / "ms-playwright"),
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
        str(MEIPASS_DIR / "ms-playwright"),
    ]

    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = candidate
            logger.info(f"✅ PLAYWRIGHT_BROWSERS_PATH = {candidate}")
            return candidate

    logger.warning("⚠️ 未找到 ms-playwright 目录")
    return None


def find_chromium_executable():
    search_roots = []
    env_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if env_root:
        search_roots.append(Path(env_root))

    search_roots.extend([
        BASE_DIR / "ms-playwright",
        MEIPASS_DIR / "ms-playwright",
    ])

    patterns = [
        "chromium-*/chrome-win/chrome.exe",
        "chromium-*/chrome-win/chrome",
    ]

    for root in search_roots:
        if not root.exists():
            continue
        for pattern in patterns:
            matches = list(root.glob(pattern))
            if matches:
                logger.info(f"✅ 找到 Chromium：{matches[0]}")
                return str(matches[0])

    return None


setup_playwright_env()


# ==========================================
# 工具函数
# ==========================================
def get_last_week_range(today: date):
    last_monday = today - timedelta(days=today.weekday() + 7)
    last_sunday = last_monday + timedelta(days=6)
    return last_monday, last_sunday


def get_db_connection():
    return pymysql.connect(**DB_CONFIG)


def build_download_filepath(download):
    suggested_name = getattr(download, "suggested_filename", "") or ""
    ext = Path(suggested_name).suffix or ".xlsx"
    filename = f"CCI_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
    return str(DOWNLOAD_DIR / filename)


def launch_browser(p):
    executable_path = find_chromium_executable()

    launch_kwargs = {
        "headless": False,
        "args": [
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
        ],
        "timeout": 60000,
    }

    if executable_path:
        launch_kwargs["executable_path"] = executable_path
    else:
        logger.warning("⚠️ 未找到显式 Chromium 路径，将使用 Playwright 默认路径")

    return p.chromium.launch(**launch_kwargs)


def login_and_download():
    with sync_playwright() as p:
        browser = None
        context = None
        video = None
        try:
            browser = launch_browser(p)
            context = browser.new_context(
                accept_downloads=True,
                record_video_dir=str(VIDEO_DIR),
                record_video_size={"width": 1280, "height": 720},
            )
            page = context.new_page()
            video = page.video
            page.set_default_timeout(30000)

            logger.info("✅ Playwright 浏览器已启动")
            # 登录、目标页均使用 www.sxcoal.com，避免跨子域名导致登录 Cookie 丢失。
            page.goto("https://www.sxcoal.com/", wait_until="domcontentloaded")

            # 定位器依据 www.sxcoal.com 中文站的 Playwright 录制流程。
            page.get_by_text("登录/注册", exact=True).click()
            page.get_by_role("textbox", name="输入用户名").fill(
                load_config_setting("SXCOAL_USER", required=True)
            )
            page.get_by_role("textbox", name="输入密码").fill(
                load_config_setting("SXCOAL_PASS", required=True)
            )
            page.get_by_role("button", name="登录", exact=True).click()

            page.wait_for_timeout(3000)
            logger.info("✅ 登录动作已提交")

            page.goto(TARGET_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            with page.expect_download(timeout=30000) as download_info:
                page.get_by_role("button", name="下载", exact=True).click()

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

            # Playwright 在 context 关闭后才会完成并落盘视频文件。
            if video:
                try:
                    logger.info(f"✅ 操作视频已保存：{video.path()}")
                except Exception:
                    logger.warning("获取视频文件路径失败", exc_info=True)

            try:
                if browser:
                    browser.close()
            except Exception:
                logger.warning("关闭 browser 失败", exc_info=True)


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

    # 你的原始规则：去掉最后两行说明/统计行
    if len(df) > 2:
        df = df.iloc[:-2].copy()

    if df.empty:
        raise ValueError("清洗后无有效数据，未执行入库。")

    import_date = datetime.today().date()
    df["import_date"] = import_date

    detail_sql = """
        INSERT INTO cci_detail
        (trade_date, price_rmb, price_usd, mom_rmb, mom_usd, import_date)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            price_rmb = VALUES(price_rmb),
            price_usd = VALUES(price_usd),
            mom_rmb = VALUES(mom_rmb),
            mom_usd = VALUES(mom_usd),
            import_date = VALUES(import_date)
    """

    # AVG(price_rmb) 会按照实际存在的数据条数平均。
    # 例如某周只有 4 条数据，则自动除以 4，不会除以 5。
    weekly_avg_sql = """
        SELECT
            AVG(price_rmb) AS priceavg,
            COUNT(*) AS data_count,
            MIN(trade_date) AS min_date,
            MAX(trade_date) AS max_date
        FROM cci_detail
        WHERE trade_date BETWEEN %s AND %s
          AND price_rmb IS NOT NULL
    """

    sum_sql = """
        INSERT INTO cci_sum (priceavg, datafile)
        VALUES (%s, %s)
    """

    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            for row in df.itertuples(index=False):
                cursor.execute(detail_sql, tuple(row))

            start, end = get_last_week_range(import_date)
            cursor.execute(weekly_avg_sql, (start, end))
            avg, data_count, min_date, max_date = cursor.fetchone()

            if avg is None or data_count == 0:
                logger.warning(
                    f"⚠️ 上周 {start} 至 {end} 没有可用于计算周均价的数据，priceavg 写入 0"
                )
                avg = 0
                data_count = 0
            else:
                logger.info(
                    f"✅ 上周均价计算完成：范围 {start} 至 {end}，"
                    f"实际数据条数={data_count}，数据日期范围={min_date} 至 {max_date}，"
                    f"均价={float(avg):.2f}"
                )

            with open(excel_path, "rb") as f:
                blob = f.read()

            cursor.execute(sum_sql, (avg, blob))

        conn.commit()

    logger.info("✅ Excel 入库完成")


def run_once():
    logger.info("=" * 60)
    logger.info("CCICrawler 启动：执行一次抓取后自动退出")
    logger.info(f"BASE_DIR = {BASE_DIR}")
    logger.info(f"DOWNLOAD_DIR = {DOWNLOAD_DIR}")
    logger.info(f"PLAYWRIGHT_BROWSERS_PATH = {os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '')}")
    logger.info("=" * 60)

    filepath = login_and_download()
    save_excel_to_mysql(filepath)

    logger.info("✅ CCICrawler 本次执行完成，程序退出")


if __name__ == "__main__":
    try:
        run_once()
        sys.exit(0)
    except Exception:
        logger.error("❌ CCICrawler 执行失败", exc_info=True)
        sys.exit(1)