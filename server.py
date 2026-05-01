#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local HTTP server for the index.html frontend."""

from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sys
import urllib.parse

from data_manager import DataManager
from models import DATA_FILE, LOG_DIR, LOG_RETENTION_DAYS, SCRAPER_LOG_PREFIX
from scraper import ProductScraper

HOST = "127.0.0.1"
PORT = 8000
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
ROOT = Path(getattr(sys, "_MEIPASS", APP_DIR))

os.chdir(APP_DIR)

if not Path(DATA_FILE).exists():
    bundled_data = ROOT / DATA_FILE
    if bundled_data.exists():
        shutil.copyfile(bundled_data, DATA_FILE)

db = DataManager()


def cleanup_old_logs():
    os.makedirs(LOG_DIR, exist_ok=True)
    cutoff = datetime.now() - timedelta(days=LOG_RETENTION_DAYS)
    prefix = f"{SCRAPER_LOG_PREFIX}-"
    for filename in os.listdir(LOG_DIR):
        if not filename.startswith(prefix) or not filename.endswith(".log"):
            continue
        path = os.path.join(LOG_DIR, filename)
        date_part = filename[len(prefix):-4]
        try:
            is_old = datetime.strptime(date_part, "%Y-%m-%d") < cutoff
        except ValueError:
            is_old = datetime.fromtimestamp(os.path.getmtime(path)) < cutoff
        if is_old:
            try:
                os.remove(path)
            except OSError:
                pass


def log_scrape_failure(url: str, display_name: str, message: str):
    cleanup_old_logs()
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, f"{SCRAPER_LOG_PREFIX}-{datetime.now():%Y-%m-%d}.log")
    timestamp = datetime.now().isoformat(timespec="seconds")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {display_name}\n")
        f.write(f"URL: {url}\n")
        f.write(f"ERROR: {message}\n\n")


def source_id(url: str) -> str:
    return urllib.parse.quote(url, safe="")


def source_status_to_frontend(status: str) -> str:
    return "pending" if status == "idle" else status


def source_status_to_backend(status: str) -> str:
    return "idle" if status == "pending" else status


def stock_status_to_frontend(status: str) -> str:
    return {
        "in-stock": "in_stock",
        "low": "low_stock",
        "out-stock": "out_of_stock",
    }.get(status, status)


def stock_status_to_backend(status: str) -> str:
    return {
        "in_stock": "in-stock",
        "low_stock": "low",
        "out_of_stock": "out-stock",
    }.get(status, status)


def to_frontend_source(entry: dict) -> dict:
    url = entry.get("url", "")
    name = entry.get("name") or url
    return {
        "id": source_id(url),
        "name": name,
        "url": url,
        "status": source_status_to_frontend(entry.get("refreshStatus", "idle")),
        "lastRefresh": entry.get("lastRefreshTime", ""),
        "failReason": entry.get("lastError", ""),
    }


def to_frontend_product(product: dict) -> dict:
    source_url = product.get("source", "")
    return {
        "id": product.get("id", ""),
        "name": product.get("name", ""),
        "price": product.get("price", 0),
        "stockStatus": stock_status_to_frontend(product.get("status", "")),
        "sourceUrl": source_url,
        "sourceId": source_id(source_url),
        "sourceName": db.get_url_display(source_url),
        "sourceStatus": source_status_to_frontend(db.get_url_status(source_url)),
        "updateTime": product.get("updateTime", ""),
    }


def read_logs() -> list[dict]:
    cleanup_old_logs()
    if not os.path.isdir(LOG_DIR):
        return []
    records = []
    for filename in sorted(os.listdir(LOG_DIR), reverse=True):
        if not filename.startswith(f"{SCRAPER_LOG_PREFIX}-") or not filename.endswith(".log"):
            continue
        path = os.path.join(LOG_DIR, filename)
        with open(path, "r", encoding="utf-8") as f:
            blocks = [block.strip() for block in f.read().split("\n\n") if block.strip()]
        for block in blocks:
            lines = block.splitlines()
            time = lines[0].strip("[]") if lines else ""
            source_name = lines[1] if len(lines) > 1 else ""
            url = lines[2].replace("URL: ", "", 1) if len(lines) > 2 else ""
            reason = lines[3].replace("ERROR: ", "", 1) if len(lines) > 3 else ""
            records.append({"time": time, "sourceName": source_name, "url": url, "reason": reason})
    return records[:200]


def response_data() -> dict:
    return {
        "sources": [to_frontend_source(entry) for entry in db.get_url_items()],
        "products": [to_frontend_product(product) for product in db.get_products()],
        "logs": read_logs(),
    }


def refresh_url(url: str) -> tuple[bool, str]:
    db.update_url_status(url, "refreshing")
    try:
        products = ProductScraper._scrape_sync(url)
        db.replace_products_for_url(url, products)
        db.update_url_status(url, "empty" if not products else "success")
        return True, ""
    except Exception as ex:
        message = str(ex)
        log_scrape_failure(url, db.get_url_display(url), message)
        db.update_url_status(url, "failed", message)
        return False, message


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/":
            self.path = "/index.html"
            return super().do_GET()
        if path == "/api/data":
            return self.send_json(response_data())
        if path == "/api/logs":
            return self.send_json({"logs": read_logs()})
        if path == "/api/export":
            csv_text = db.export_url_csv_text()
            body = ("\ufeff" + csv_text).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=monitor_urls_export.csv")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        payload = self.read_json()
        if path == "/api/sources":
            url = str(payload.get("url", "")).strip()
            name = str(payload.get("name", "")).strip()
            if not url.startswith(("http://", "https://")):
                return self.send_json({"ok": False, "error": "网址格式不正确"}, 400)
            created = db.add_url(url, name)
            refresh_ok = None
            refresh_error = ""
            if created:
                refresh_ok, refresh_error = refresh_url(url)
            return self.send_json({
                "ok": True,
                "created": created,
                "refreshOk": refresh_ok,
                "refreshError": refresh_error,
                "data": response_data(),
            })
        if path == "/api/refresh":
            url = self.url_from_payload(payload)
            if not url:
                return self.send_json({"ok": False, "error": "来源不存在"}, 404)
            ok, message = refresh_url(url)
            return self.send_json({"ok": ok, "error": message, "data": response_data()})
        if path == "/api/refresh_all":
            urls = db.get_urls()
            if urls:
                max_workers = min(8, max(2, len(urls)))
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    results = list(executor.map(refresh_url, urls))
                results = [
                    {"url": url, "ok": ok, "error": message}
                    for url, (ok, message) in zip(urls, results)
                ]
            else:
                results = []
            return self.send_json({"ok": True, "results": results, "data": response_data()})
        if path == "/api/import":
            added = db.import_urls_from_text(str(payload.get("text", "")))
            return self.send_json({"ok": True, "added": added, "data": response_data()})
        if path == "/api/logs/clear":
            if os.path.isdir(LOG_DIR):
                for filename in os.listdir(LOG_DIR):
                    if filename.startswith(f"{SCRAPER_LOG_PREFIX}-") and filename.endswith(".log"):
                        try:
                            os.remove(os.path.join(LOG_DIR, filename))
                        except OSError:
                            pass
            return self.send_json({"ok": True, "data": response_data()})
        return self.send_json({"ok": False, "error": "未知接口"}, 404)

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        payload = self.read_json()
        if path == "/api/sources":
            old_url = self.url_from_payload(payload)
            new_url = str(payload.get("url", "")).strip()
            name = str(payload.get("name", "")).strip()
            if not old_url:
                return self.send_json({"ok": False, "error": "来源不存在"}, 404)
            if not new_url.startswith(("http://", "https://")):
                return self.send_json({"ok": False, "error": "网址格式不正确"}, 400)
            entry = db._find_url_entry(old_url)
            if old_url != new_url and db._find_url_entry(new_url):
                return self.send_json({"ok": False, "error": "该网址已存在"}, 400)
            entry["url"] = new_url
            entry["name"] = name
            for product in db.data["products"]:
                if product.get("source") == old_url:
                    product["source"] = new_url
            db.save()
            return self.send_json({"ok": True, "data": response_data()})
        return self.send_json({"ok": False, "error": "未知接口"}, 404)

    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        payload = self.read_json()
        if path == "/api/sources":
            url = self.url_from_payload(payload)
            if not url:
                return self.send_json({"ok": False, "error": "来源不存在"}, 404)
            db.remove_url(url)
            return self.send_json({"ok": True, "data": response_data()})
        return self.send_json({"ok": False, "error": "未知接口"}, 404)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    def url_from_payload(self, payload: dict) -> str:
        url = str(payload.get("url", "")).strip()
        if url:
            return url
        source_id_value = str(payload.get("id", "")).strip()
        if source_id_value:
            return urllib.parse.unquote(source_id_value)
        return ""

    def send_json(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    cleanup_old_logs()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"前端地址: http://{HOST}:{PORT}")
    print("按 Ctrl+C 停止服务")
    server.serve_forever()


if __name__ == "__main__":
    main()
