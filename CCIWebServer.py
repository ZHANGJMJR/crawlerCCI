import sys
import os
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from flask import Flask, send_from_directory
from waitress import serve


# ==========================================
# 基础目录
# ==========================================
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

DOWNLOAD_DIR = BASE_DIR / "downloads"
LOG_DIR = BASE_DIR / "logs"

for p in [DOWNLOAD_DIR, LOG_DIR]:
    p.mkdir(parents=True, exist_ok=True)

os.chdir(str(BASE_DIR))


# ==========================================
# 日志
# ==========================================
logger = logging.getLogger("CCIWebServer")
logger.setLevel(logging.INFO)
logger.handlers.clear()
logger.propagate = False

formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

file_handler = TimedRotatingFileHandler(
    filename=str(LOG_DIR / "cci_webserver.log"),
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
# Web 下载服务
# ==========================================
app = Flask(__name__)


def get_latest_xlsx_file():
    files = [f for f in DOWNLOAD_DIR.iterdir() if f.is_file() and f.suffix.lower() == ".xlsx"]
    if not files:
        return None
    return max(files, key=lambda x: x.stat().st_mtime)


@app.route("/")
def index():
    latest_file = get_latest_xlsx_file()
    if latest_file:
        return (
            "<h3>CCI 文件下载服务正常</h3>"
            f"<p>最新文件：{latest_file.name}</p>"
            '<p><a href="/getlatestcci">点击下载最新 CCI 文件</a></p>'
            '<p><a href="/health">健康检查</a></p>'
        )
    return (
        "<h3>CCI 文件下载服务正常</h3>"
        "<p>当前 downloads 目录暂无 xlsx 文件。</p>"
        '<p><a href="/health">健康检查</a></p>'
    )


@app.route("/getlatestcci")
def getlatestcci():
    logger.info("【HTTP】访问 /getlatestcci 接口")
    latest_file = get_latest_xlsx_file()
    if not latest_file:
        return "暂无文件", 404
    return send_from_directory(str(DOWNLOAD_DIR), latest_file.name, as_attachment=True)


@app.route("/health")
def health():
    return "OK", 200


if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("CCIWebServer 启动")
    logger.info(f"BASE_DIR = {BASE_DIR}")
    logger.info(f"DOWNLOAD_DIR = {DOWNLOAD_DIR}")
    logger.info("访问地址：http://127.0.0.1:8899/getlatestcci")
    logger.info("=" * 60)

    serve(app, host="0.0.0.0", port=8899, threads=10)
