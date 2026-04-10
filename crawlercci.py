import sys
import os

# 打包 playwright 支持
if getattr(sys, 'frozen', False):
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(sys._MEIPASS, "ms-playwright")

import logging
from logging.handlers import TimedRotatingFileHandler
import pandas as pd
import pymysql
from datetime import datetime, timedelta
from playwright.sync_api import sync_playwright
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
import traceback
import threading
import time
import subprocess

from flask import Flask, send_from_directory
from waitress import serve

# ==========================================
# 基础目录
# ==========================================
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
LOG_DIR = os.path.join(BASE_DIR, "logs")
VIDEO_DIR = os.path.join(BASE_DIR, "videos")
CONFIG_FILE = os.path.join(BASE_DIR, "config.txt")

os.makedirs(DOWNLOAD_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(VIDEO_DIR, exist_ok=True)

# ==========================================
# 日志初始化
# ==========================================
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.handlers = []

formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

log_handler = TimedRotatingFileHandler(
    filename=os.path.join(LOG_DIR, "cci.log"),
    when="midnight",
    interval=1,
    backupCount=30,
    encoding="utf-8",
    delay=True
)
log_handler.setFormatter(formatter)
logger.addHandler(log_handler)

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
logger.addHandler(console_handler)

logging.getLogger('werkzeug').setLevel(logging.ERROR)
logging.getLogger('waitress').setLevel(logging.INFO)


# ==========================================
# 读取配置文件
# ==========================================
def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("TARGET_URL="):
                    url = line.split("=", 1)[1].strip()
                    logger.info(f"✅ 已加载配置 URL: {url}")
                    return url
    except:
        logger.warning("⚠️ config.txt 不存在或格式错误，使用默认URL")

    return "https://www.sxcoal.com/data/detail/FW2707R"


TARGET_URL = load_config()

# ==========================================
# 启动日志
# ==========================================
logger.info("=" * 60)
logger.info("程序启动！BASE_DIR = " + BASE_DIR)
logger.info("DOWNLOAD_DIR = " + DOWNLOAD_DIR)
logger.info("VIDEO_DIR    = " + VIDEO_DIR)
logger.info("配置文件路径: " + CONFIG_FILE)
logger.info("=" * 60)

# ==========================================
# 账号配置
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
}


# ==========================================
# 工具函数
# ==========================================
def get_last_week_range(today: datetime.date):
    last_monday = today - timedelta(days=today.weekday() + 7)
    last_sunday = last_monday + timedelta(days=6)
    return last_monday, last_sunday


def save_excel_to_mysql(excel_path: str):
    try:
        logger.info("开始解析Excel：" + excel_path)
        df = pd.read_excel(excel_path, skiprows=8, header=None)
        df = df.iloc[:, 0:5]
        df.columns = ["trade_date", "price_rmb", "price_usd", "mom_rmb", "mom_usd"]

        df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce").dt.date
        df = df.dropna(subset=["trade_date", "price_rmb", "price_usd"])

        if len(df) > 2:
            df = df.iloc[:-2]

        import_date = datetime.today().date()
        df["import_date"] = import_date

        conn = pymysql.connect(**DB_CONFIG)
        cursor = conn.cursor()

        sql = """
        INSERT INTO cci_detail (trade_date, price_rmb, price_usd, mom_rmb, mom_usd, import_date)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
            price_rmb=VALUES(price_rmb),price_usd=VALUES(price_usd),
            mom_rmb=VALUES(mom_rmb),mom_usd=VALUES(mom_usd),import_date=VALUES(import_date)
        """
        for _, row in df.iterrows():
            cursor.execute(sql, tuple(row))
        conn.commit()

        start, end = get_last_week_range(import_date)
        cursor.execute("SELECT AVG(price_rmb) FROM cci_detail WHERE trade_date BETWEEN %s AND %s", (start, end))
        avg = cursor.fetchone()[0] or 0

        with open(excel_path, "rb") as f:
            blob = f.read()

        cursor.execute("INSERT INTO cci_sum (priceavg, datafile) VALUES (%s,%s)", (avg, blob))
        conn.commit()

        cursor.close()
        conn.close()
        logger.info(f"入库成功，均价={avg:.2f}")

    except Exception as e:
        logger.error("入库失败", exc_info=True)
        raise


# ==========================================
# 主抓取流程
# ==========================================
def main():
    try:
        subprocess.run(["taskkill", "/F", "/IM", "chrome.exe"], shell=True, capture_output=True)
        subprocess.run(["taskkill", "/F", "/IM", "ms-playwright.exe"], shell=True, capture_output=True)
        subprocess.run(["taskkill", "/F", "/IM", "playwright.exe"], shell=True, capture_output=True)
        logger.info("✅ 已清理浏览器残留进程")
    except:
        pass

    logger.info("===== 开始抓取 CCI 数据 =====")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=False,
                args=["--no-sandbox", "--disable-gpu"]
            )
            context = browser.new_context(
                accept_downloads=True,
                record_video_dir=VIDEO_DIR,
                record_video_size={"width": 1280, "height": 720}
            )

            page = context.new_page()
            logger.info("Playwright 浏览器已启动")

            page.wait_for_timeout(1000)
            page.goto("https://www.sxcoal.com/en")
            page.wait_for_timeout(2000)

            page.get_by_text("Sign in", exact=True).click()
            page.wait_for_timeout(2000)

            page.wait_for_selector("input[placeholder*='Enter user']")
            page.get_by_placeholder("Enter user name / e-mail start").fill(SXCOAL_USER)
            page.wait_for_timeout(1000)
            page.get_by_placeholder("Password").fill(SXCOAL_PASS)
            page.wait_for_timeout(1000)
            page.get_by_role("button", name="Login").click()
            page.wait_for_timeout(2000)
            logger.info("登录完成")

            page.goto(TARGET_URL)
            page.wait_for_timeout(2000)

            with page.expect_download(timeout=20000) as d:
                page.locator("button[title='下载数据表']").click()
                page.wait_for_timeout(1000)

            download = d.value
            ymd = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
            filename = f"CCI_{ymd}.xlsx"
            filepath = os.path.join(DOWNLOAD_DIR, filename)
            download.save_as(filepath)
            logger.info(f"文件下载完成：{filepath}")

            context.close()
            browser.close()
            logger.info("浏览器已正常关闭")

        save_excel_to_mysql(filepath)
        logger.info("===== CCI 抓取全部完成 =====")

    except Exception as e:
        logger.error("主流程执行失败", exc_info=True)
        raise


# ==========================================
# 定时任务
# ==========================================
def safe_job():
    try:
        main()
        now = datetime.now()
        if now.hour >= 17:
            logger.info("✅ 17点任务完成，今日抓取结束，Web服务持续运行")
    except Exception:
        logger.error("定时任务异常：\n" + traceback.format_exc())


# ==========================================
# Flask 下载接口
# ==========================================
app = Flask(__name__)


@app.route("/getlatestcci")
def getlatestcci():
    logger.info("【HTTP】访问 /getlatestcci 接口")
    if not os.path.exists(DOWNLOAD_DIR):
        return "目录不存在", 404
    files = os.listdir(DOWNLOAD_DIR)
    xlsx_files = [f for f in files if f.lower().endswith(".xlsx")]
    if not xlsx_files:
        return "暂无文件", 404
    xlsx_files.sort(key=lambda x: os.path.getmtime(os.path.join(DOWNLOAD_DIR, x)), reverse=True)
    latest_file = xlsx_files[0]
    return send_from_directory(DOWNLOAD_DIR, latest_file, as_attachment=True)


def run_server():
    logger.info("✅ WSGI 服务启动：http://127.0.0.1:8899/getlatestcci")
    serve(app, host="0.0.0.0", port=8899, threads=10)


# ==========================================
# 定时配置
# ==========================================
CRON_FILE = os.path.join(BASE_DIR, "cron.txt")


def load_cron():
    try:
        with open(CRON_FILE, "r", encoding="utf-8") as f:
            cron = f.read().strip()
        logger.info(f"✅ 加载定时任务：{cron}")
        return cron
    except:
        return "0 1,3,17 * * *"


CRON_EXPRESSION = load_cron()

# ==========================================
# 启动
# ==========================================
if __name__ == "__main__":
    main()
    threading.Thread(target=run_server, daemon=True).start()

    scheduler = BlockingScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        safe_job,
        CronTrigger.from_crontab(CRON_EXPRESSION),
        max_instances=1,
        coalesce=True
    )

    logger.info("✅ 服务全部启动完成")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("程序退出")