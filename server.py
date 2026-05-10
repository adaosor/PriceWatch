#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP API used by the desktop window wrapper."""

from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor, as_completed
import base64
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import random
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid

from data_manager import DataManager
from models import DATA_FILE, LOG_DIR, LOG_RETENTION_DAYS, SCRAPER_LOG_PREFIX, URL_EXPORT_FILE
from scraper import ProductScraper

HOST = "127.0.0.1"
API_TOKEN = secrets.token_urlsafe(32)
MAX_JSON_BODY_BYTES = 1024 * 1024
MAX_URL_LENGTH = 2048
ALLOWED_HOSTS = {HOST, "localhost"}
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
ROOT = Path(getattr(sys, "_MEIPASS", APP_DIR))

os.chdir(APP_DIR)

if not Path(DATA_FILE).exists():
    bundled_data = ROOT / DATA_FILE
    if bundled_data.exists():
        shutil.copyfile(bundled_data, DATA_FILE)

db = DataManager()

CAPTCHA_KEYWORDS = (
    "验证您是真人",
    "验证您是真人",
    "请完成以下操作",
    "滑块",
    "拖动到最右边",
    "captcha",
    "challenge",
    "verify you are human",
)
BATCH_SIZE_LIMIT = 3
MIN_REFRESH_CONCURRENCY = 1
DEFAULT_BATCH_DELAY_SECONDS = (4.0, 10.0)
CAPTCHA_PAUSE_MINUTES = 45
MAX_BACKOFF_MINUTES = 180


class RequestRejected(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.message = message
        self.status = status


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


def stock_status_to_frontend(status: str) -> str:
    return {
        "in-stock": "in_stock",
        "low": "low_stock",
        "out-stock": "out_of_stock",
    }.get(status, status)


def to_frontend_source(entry: dict) -> dict:
    url = entry.get("url", "")
    name = entry.get("name") or url
    pause_until = entry.get("pauseUntil", "")
    return {
        "id": source_id(url),
        "name": name,
        "url": url,
        "status": source_status_to_frontend(entry.get("refreshStatus", "idle")),
        "lastRefresh": entry.get("lastRefreshTime", ""),
        "failReason": entry.get("lastError", ""),
        "failCount": entry.get("refreshFailCount", 0),
        "pauseUntil": pause_until,
        "pauseReason": entry.get("pauseReason", ""),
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
        "storage": db.get_storage_status(),
        "settings": db.get_settings(),
    }


def is_captcha_or_human_verification(message: str) -> bool:
    lowered = str(message or "").lower()
    return any(keyword.lower() in lowered for keyword in CAPTCHA_KEYWORDS)


def compute_failure_pause_minutes(
    fail_count: int,
    verification_hit: bool,
    failure_backoff_enabled: bool,
    pause_on_verification_enabled: bool,
) -> int:
    if verification_hit and pause_on_verification_enabled:
        return CAPTCHA_PAUSE_MINUTES
    if not failure_backoff_enabled:
        return 0
    if fail_count <= 0:
        return 0
    return min(MAX_BACKOFF_MINUTES, int(math.pow(2, min(fail_count - 1, 6)) * 2))


def pause_until_from_now(minutes: int) -> str:
    if minutes <= 0:
        return ""
    return (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def random_delay_seconds(start: float, end: float) -> float:
    low = min(start, end)
    high = max(start, end)
    return random.uniform(low, high)


def write_export_csv_file() -> Path:
    export_path = APP_DIR / URL_EXPORT_FILE
    body = ("\ufeff" + db.export_url_csv_text()).encode("utf-8")
    export_path.write_bytes(body)
    return export_path


def show_desktop_notification(title: str, message: str):
    title = str(title or "价格提醒").strip()[:120]
    message = str(message or "").strip()[:1000]
    if not message:
        return

    def worker():
        if sys.platform.startswith("win"):
            try:
                title_b64 = base64.b64encode(title.encode("utf-8")).decode("ascii")
                message_b64 = base64.b64encode(message.encode("utf-8")).decode("ascii")
                script = f"""
$title = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{title_b64}'))
$message = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{message_b64}'))
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Icon = [System.Drawing.SystemIcons]::Information
$notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
$notify.BalloonTipTitle = $title
$notify.BalloonTipText = $message
$notify.Visible = $true
[System.Media.SystemSounds]::Exclamation.Play()
$notify.ShowBalloonTip(8000)
Start-Sleep -Seconds 9
$notify.Dispose()
"""
                encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True).start()


def is_local_request_host(value: str) -> bool:
    host = value.split(":", 1)[0].strip("[]").lower()
    return host in ALLOWED_HOSTS


def is_allowed_origin(value: str, host_header: str) -> bool:
    if not value:
        return True
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "http":
        return False
    origin_host = (parsed.hostname or "").lower()
    request_host = host_header.split(":", 1)[0].strip("[]").lower()
    return origin_host in ALLOWED_HOSTS and origin_host == request_host


def validate_monitor_url(url: str) -> tuple[bool, str]:
    if len(url) > MAX_URL_LENGTH:
        return False, "网址过长"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False, "网址格式不正确"

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "网址格式不正确"
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return False, "不允许监控本机地址"

    try:
        ip = ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        return True, ""

    if any([ip.is_loopback, ip.is_private, ip.is_link_local, ip.is_multicast, ip.is_reserved, ip.is_unspecified]):
        return False, "不允许监控本机或内网地址"
    return True, ""


def refresh_url(url: str) -> tuple[bool, str]:
    if db.is_url_paused(url):
        meta = db.get_url_refresh_meta(url)
        pause_reason = meta.get("pauseReason", "") or "当前来源处于暂停期"
        pause_until = meta.get("pauseUntil", "")
        message = f"{pause_reason}，暂停至 {pause_until}" if pause_until else pause_reason
        db.update_url_status(url, "paused", message)
        return False, message

    db.update_url_status(url, "refreshing")
    try:
        products, strategy = ProductScraper.scrape_with_strategy(url, db.get_url_strategy(url))
        db.replace_products_for_url(url, products)
        if strategy:
            db.set_url_strategy(url, strategy)
        db.mark_refresh_success(url)
        db.update_url_status(url, "empty" if not products else "success")
        return True, ""
    except Exception as ex:
        message = str(ex)
        settings = db.get_settings()
        verification_hit = is_captcha_or_human_verification(message)
        fail_count = db.get_url_refresh_meta(url).get("refreshFailCount", 0) + 1
        pause_minutes = compute_failure_pause_minutes(
            fail_count,
            verification_hit,
            settings.get("failureBackoffEnabled", True),
            settings.get("pauseOnVerificationEnabled", True),
        )
        pause_reason = "命中验证，已暂停该来源" if verification_hit else "连续失败，已自动退避"
        pause_until = pause_until_from_now(pause_minutes)
        db.clear_products_for_url(url)
        log_scrape_failure(url, db.get_url_display(url), message)
        db.mark_refresh_failure(
            url,
            message,
            pause_until if pause_minutes > 0 else "",
            pause_reason if pause_minutes > 0 else "",
        )
        db.update_url_status(url, "paused" if pause_minutes > 0 else "failed", message)
        if pause_minutes > 0:
            message = f"{message}；{pause_reason} {pause_minutes} 分钟"
        return False, message


class RefreshTaskManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._tasks: dict[str, dict] = {}
        self._latest_id = ""

    def start(self, urls: list[str], max_workers: int = 8, batch_refresh_enabled: bool = True) -> dict:
        with self._lock:
            active = self._active_task()
            if active:
                return active

            task_id = uuid.uuid4().hex
            task = {
                "id": task_id,
                "status": "running" if urls else "completed",
                "total": len(urls),
                "completed": 0,
                "ok": 0,
                "failed": 0,
                "skipped": 0,
                "results": [],
                "maxWorkers": max_workers,
                "batchRefreshEnabled": batch_refresh_enabled,
                "startedAt": datetime.now().isoformat(timespec="seconds"),
                "finishedAt": "" if urls else datetime.now().isoformat(timespec="seconds"),
            }
            self._tasks[task_id] = task
            self._latest_id = task_id

        if urls:
            thread = threading.Thread(target=self._run, args=(task_id, urls, max_workers, batch_refresh_enabled), daemon=True)
            thread.start()
        return self.get(task_id)

    def get(self, task_id: str = "") -> dict | None:
        with self._lock:
            if not task_id:
                task_id = self._latest_id
            task = self._tasks.get(task_id)
            return self._snapshot(task) if task else None

    def _active_task(self) -> dict | None:
        if self._latest_id:
            latest = self._tasks.get(self._latest_id)
            if latest and latest.get("status") == "running":
                return self._snapshot(latest)
        return None

    def _run(self, task_id: str, urls: list[str], max_workers: int, batch_refresh_enabled: bool):
        urls = [url for url in urls if url]
        if batch_refresh_enabled:
            worker_count = min(max(MIN_REFRESH_CONCURRENCY, max_workers // 2 or 1), BATCH_SIZE_LIMIT, max(1, len(urls)))
            batch_size = min(BATCH_SIZE_LIMIT, worker_count, max(1, len(urls)))
        else:
            worker_count = min(max(MIN_REFRESH_CONCURRENCY, max_workers), max(1, len(urls)))
            batch_size = len(urls) or 1
        for batch_start in range(0, len(urls), batch_size):
            batch = urls[batch_start:batch_start + batch_size]
            with ThreadPoolExecutor(max_workers=min(worker_count, len(batch))) as executor:
                futures = {executor.submit(refresh_url, url): url for url in batch}
                for future in as_completed(futures):
                    url = futures[future]
                    try:
                        ok, message = future.result()
                    except Exception as ex:
                        ok, message = False, str(ex)
                    self._record_result(task_id, url, ok, message)
            if batch_refresh_enabled and batch_start + batch_size < len(urls):
                time.sleep(random_delay_seconds(*DEFAULT_BATCH_DELAY_SECONDS))
        self._finish(task_id)

    def _record_result(self, task_id: str, url: str, ok: bool, message: str):
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            task["completed"] += 1
            if ok:
                task["ok"] += 1
            else:
                task["failed"] += 1
                if "暂停至" in str(message):
                    task["skipped"] += 1
            task["results"].append({"url": url, "ok": ok, "error": message})

    def _finish(self, task_id: str):
        with self._lock:
            task = self._tasks.get(task_id)
            if task:
                task["status"] = "completed"
                task["finishedAt"] = datetime.now().isoformat(timespec="seconds")

    def _snapshot(self, task: dict | None) -> dict | None:
        if not task:
            return None
        snapshot = task.copy()
        snapshot["results"] = list(task.get("results", []))
        return snapshot


refresh_tasks = RefreshTaskManager()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def is_api_path(self, path: str) -> bool:
        return path == "/api" or path.startswith("/api/")

    def authorize_api_request(self, parsed):
        host_header = self.headers.get("Host", "")
        if not is_local_request_host(host_header):
            raise RequestRejected("非法 Host", 403)

        origin = self.headers.get("Origin", "")
        referer = self.headers.get("Referer", "")
        if not is_allowed_origin(origin, host_header):
            raise RequestRejected("非法 Origin", 403)
        if referer and not is_allowed_origin(referer, host_header):
            raise RequestRejected("非法 Referer", 403)

        params = urllib.parse.parse_qs(parsed.query)
        query_token = (params.get("token") or [""])[0]
        header_token = self.headers.get("X-App-Token", "")
        token = header_token or query_token
        if not token or not hmac.compare_digest(token, API_TOKEN):
            raise RequestRejected("未授权请求", 401)

    def send_html(self, filename: str):
        path = ROOT / filename
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return self.send_error(404, f"{filename} not found")
        body = text.replace("__APP_TOKEN__", API_TOKEN).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if self.is_api_path(path):
            try:
                self.authorize_api_request(parsed)
            except RequestRejected as ex:
                return self.send_json({"ok": False, "error": ex.message}, ex.status)
        if path in {"/", "/index.html"}:
            return self.send_html("index.html")
        if path == "/settings.html":
            return self.send_html("settings.html")
        if path == "/api/data":
            return self.send_json(response_data())
        if path == "/api/logs":
            return self.send_json({"logs": read_logs()})
        if path == "/api/settings":
            return self.send_json({"ok": True, "settings": db.get_settings()})
        if path == "/api/refresh_task":
            params = urllib.parse.parse_qs(parsed.query)
            task_id = (params.get("id") or [""])[0]
            task = refresh_tasks.get(task_id)
            if not task:
                return self.send_json({"ok": False, "error": "刷新任务不存在"}, 404)
            return self.send_json({"ok": True, "task": task, "data": response_data()})
        if path == "/api/export":
            export_path = write_export_csv_file()
            body = export_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=monitor_urls_export.csv")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if self.is_api_path(path):
                self.authorize_api_request(parsed)
            payload = self.read_json()
        except RequestRejected as ex:
            return self.send_json({"ok": False, "error": ex.message}, ex.status)
        if path == "/api/sources":
            url = str(payload.get("url", "")).strip()
            name = str(payload.get("name", "")).strip()
            valid, message = validate_monitor_url(url)
            if not valid:
                return self.send_json({"ok": False, "error": message}, 400)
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
            urls = db.get_refreshable_urls()
            settings = db.get_settings()
            task = refresh_tasks.start(
                urls,
                settings.get("refreshConcurrency", 8),
                settings.get("batchRefreshEnabled", True),
            )
            return self.send_json({
                "ok": True,
                "task": task,
                "results": task.get("results", []),
                "data": response_data(),
            })
        if path == "/api/import":
            added = db.import_urls_from_text(
                str(payload.get("text", "")),
                lambda url: validate_monitor_url(url)[0],
            )
            return self.send_json({"ok": True, "added": added, "data": response_data()})
        if path == "/api/export":
            export_path = write_export_csv_file()
            return self.send_json({
                "ok": True,
                "filename": URL_EXPORT_FILE,
                "path": str(export_path),
            })
        if path == "/api/settings":
            settings = db.update_settings(payload.get("settings", payload))
            return self.send_json({"ok": True, "settings": settings, "data": response_data()})
        if path == "/api/notify":
            show_desktop_notification(
                str(payload.get("title", "价格提醒")),
                str(payload.get("message", payload.get("body", ""))),
            )
            return self.send_json({"ok": True})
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
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if self.is_api_path(path):
                self.authorize_api_request(parsed)
            payload = self.read_json()
        except RequestRejected as ex:
            return self.send_json({"ok": False, "error": ex.message}, ex.status)
        if path == "/api/sources":
            old_url = self.url_from_payload(payload)
            new_url = str(payload.get("url", "")).strip()
            name = str(payload.get("name", "")).strip()
            if not old_url:
                return self.send_json({"ok": False, "error": "来源不存在"}, 404)
            valid, message = validate_monitor_url(new_url)
            if not valid:
                return self.send_json({"ok": False, "error": message}, 400)
            updated, message = db.update_url(old_url, new_url, name)
            if not updated:
                return self.send_json({"ok": False, "error": message}, 400)
            return self.send_json({"ok": True, "data": response_data()})
        return self.send_json({"ok": False, "error": "未知接口"}, 404)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if self.is_api_path(path):
                self.authorize_api_request(parsed)
            payload = self.read_json()
        except RequestRejected as ex:
            return self.send_json({"ok": False, "error": ex.message}, ex.status)
        if path == "/api/sources":
            if isinstance(payload.get("urls"), list):
                urls = [str(url).strip() for url in payload.get("urls", []) if str(url).strip()]
                if not urls:
                    return self.send_json({"ok": False, "error": "请选择要删除的来源"}, 400)
                removed = db.remove_urls(urls)
                return self.send_json({"ok": True, "removed": removed, "data": response_data()})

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
        if length > MAX_JSON_BODY_BYTES:
            raise RequestRejected("请求体过大", 413)
        raw = self.rfile.read(length).decode("utf-8")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise RequestRejected("JSON 格式不正确", 400)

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
