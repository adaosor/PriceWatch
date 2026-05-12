# -*- coding: utf-8 -*-
"""Monitor data persistence, import, and export."""

from datetime import datetime
import csv
import hashlib
import io
import json
import os
import shutil
import tempfile
from threading import RLock
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from models import DATA_FILE

DEFAULT_SETTINGS = {
    "autoRefreshMinutes": 0,
    "refreshConcurrency": 8,
    "desktopAlertEnabled": True,
    "rememberProductFiltersEnabled": True,
    "storedProductFilters": {},
    "randomizeRefreshInterval": True,
    "batchRefreshEnabled": True,
    "failureBackoffEnabled": True,
    "pauseOnVerificationEnabled": True,
    "priceAlerts": [],
}

DEFAULT_URL_ENTRY = {
    "url": "",
    "name": "",
    "lastRefreshTime": "",
    "refreshStatus": "idle",
    "lastError": "",
    "lastScrapeStrategy": "",
    "refreshFailCount": 0,
    "pauseUntil": "",
    "pauseReason": "",
}

PRODUCT_STOCK_FILTERS = {"", "available", "in_stock", "low_stock", "out_of_stock"}
PRODUCT_UPDATE_TIME_FILTERS = {"", "today", "3days", "7days", "30days"}

class DataManager:
    """数据持久化管理（JSON存储）"""
    
    def __init__(self, filepath: str = DATA_FILE):
        self.filepath = filepath
        self._lock = RLock()
        self.last_load_error = ""
        self.last_backup_path = ""
        self.data = self._normalize_data(self._load())
    
    def _load(self) -> Dict:
        """加载数据"""
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, 'r', encoding='utf-8-sig') as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError) as ex:
                self.last_load_error = f"{type(ex).__name__}: {ex}"
                self.last_backup_path = self._backup_unreadable_file()
        return {"urls": [], "products": [], "settings": DEFAULT_SETTINGS.copy()}

    def _backup_unreadable_file(self) -> str:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = f"{self.filepath}.corrupt-{timestamp}.bak"
        try:
            shutil.copy2(self.filepath, backup_path)
            return backup_path
        except OSError:
            return ""

    def _normalize_data(self, data: Dict) -> Dict:
        """兼容旧版 urls 字符串列表，并升级为可保存自定义名称的结构。"""
        if not isinstance(data, dict):
            data = {}
        data.setdefault("urls", [])
        data.setdefault("products", [])
        data.setdefault("settings", {})
        if not isinstance(data["urls"], list):
            data["urls"] = []
        if not isinstance(data["products"], list):
            data["products"] = []

        normalized_urls = []
        seen = set()
        for entry in data["urls"]:
            if isinstance(entry, dict):
                url = self._normalize_url(entry.get("url", ""))
                name = str(entry.get("name", "")).strip()
                last_refresh = str(entry.get("lastRefreshTime", "")).strip()
                status = str(entry.get("refreshStatus", "")).strip() or "idle"
                last_error = str(entry.get("lastError", "")).strip()
                last_strategy = str(entry.get("lastScrapeStrategy", "")).strip()
                try:
                    fail_count = max(0, int(entry.get("refreshFailCount", 0) or 0))
                except (TypeError, ValueError):
                    fail_count = 0
                pause_until = str(entry.get("pauseUntil", "")).strip()
                pause_reason = str(entry.get("pauseReason", "")).strip()
            else:
                url = self._normalize_url(entry)
                name = ""
                last_refresh = ""
                status = "idle"
                last_error = ""
                last_strategy = ""
                fail_count = 0
                pause_until = ""
                pause_reason = ""
            if not url or url in seen:
                continue
            seen.add(url)
            normalized_urls.append({
                "url": url,
                "name": name,
                "lastRefreshTime": last_refresh,
                "refreshStatus": status,
                "lastError": last_error,
                "lastScrapeStrategy": last_strategy,
                "refreshFailCount": fail_count,
                "pauseUntil": pause_until,
                "pauseReason": pause_reason,
            })

        data["urls"] = normalized_urls
        data["products"] = [product for product in data["products"] if isinstance(product, dict)]
        for product in data["products"]:
            product["source"] = self._normalize_url(product.get("source", ""))
            if "sourceProductId" not in product:
                product["sourceProductId"] = self._legacy_source_product_id(product)
        data["settings"] = self._normalize_settings(data.get("settings", {}))
        return data

    def _normalize_url(self, url) -> str:
        text = str(url or "").strip()
        if not text:
            return ""
        parts = urlsplit(text)
        if not parts.scheme or not parts.netloc:
            return text
        path = parts.path or ""
        if path == "/":
            path = ""
        return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment)).strip()

    def _normalize_settings(self, settings: Dict) -> Dict:
        if not isinstance(settings, dict):
            settings = {}
        try:
            interval = int(settings.get("autoRefreshMinutes", 0) or 0)
        except (TypeError, ValueError):
            interval = 0
        interval = max(0, min(interval, 1440))

        try:
            concurrency = int(settings.get("refreshConcurrency", 8) or 8)
        except (TypeError, ValueError):
            concurrency = 8
        concurrency = max(1, min(concurrency, 32))

        desktop_alert_enabled = bool(settings.get("desktopAlertEnabled", True))
        remember_product_filters_enabled = bool(settings.get("rememberProductFiltersEnabled", True))
        stored_product_filters = self._normalize_stored_product_filters(settings.get("storedProductFilters", {}))
        randomize_refresh_interval = bool(settings.get("randomizeRefreshInterval", True))
        batch_refresh_enabled = bool(settings.get("batchRefreshEnabled", True))
        failure_backoff_enabled = bool(settings.get("failureBackoffEnabled", True))
        pause_on_verification_enabled = bool(settings.get("pauseOnVerificationEnabled", True))
        alerts = []
        for idx, alert in enumerate(settings.get("priceAlerts", [])):
            if not isinstance(alert, dict):
                continue
            keyword = str(alert.get("keyword", "")).strip()
            if not keyword:
                continue
            try:
                target_price = round(float(alert.get("targetPrice", 0) or 0), 2)
            except (TypeError, ValueError):
                continue
            if target_price <= 0:
                continue
            alert_id = str(alert.get("id", "")).strip() or self._settings_alert_id(keyword, target_price, idx)
            alerts.append({
                "id": alert_id,
                "keyword": keyword,
                "targetPrice": target_price,
                "priceMode": self._normalize_alert_price_mode(alert.get("priceMode", "price")),
                "stockStatus": self._normalize_alert_stock_status(alert.get("stockStatus", "any")),
                "enabled": bool(alert.get("enabled", True)),
            })

        return {
            "autoRefreshMinutes": interval,
            "refreshConcurrency": concurrency,
            "desktopAlertEnabled": desktop_alert_enabled,
            "rememberProductFiltersEnabled": remember_product_filters_enabled,
            "storedProductFilters": stored_product_filters,
            "randomizeRefreshInterval": randomize_refresh_interval,
            "batchRefreshEnabled": batch_refresh_enabled,
            "failureBackoffEnabled": failure_backoff_enabled,
            "pauseOnVerificationEnabled": pause_on_verification_enabled,
            "priceAlerts": alerts,
        }

    def _normalize_stored_product_filters(self, value) -> Dict:
        if not isinstance(value, dict):
            value = {}

        source = str(value.get("source", "") or "").strip()
        stock = str(value.get("stock", "") or "").strip()
        update_time = str(value.get("updateTime", "") or "").strip()
        keyword = str(value.get("keyword", "") or "").strip()
        price_display_mode = self._normalize_alert_price_mode(value.get("priceDisplayMode", "price"))
        sort_field = "displayPrice" if str(value.get("sortField", "") or "").strip() == "displayPrice" else ""
        sort_order = str(value.get("sortOrder", "") or "").strip()
        if sort_order not in {"asc", "desc"}:
            sort_order = ""
        if not sort_field:
            sort_order = ""

        def normalize_number(raw) -> str:
            text = str(raw or "").strip()
            if not text:
                return ""
            try:
                number = float(text)
            except (TypeError, ValueError):
                return ""
            if number < 0:
                return ""
            if number.is_integer():
                return str(int(number))
            return str(number)

        return {
            "source": source,
            "stock": stock if stock in PRODUCT_STOCK_FILTERS else "",
            "updateTime": update_time if update_time in PRODUCT_UPDATE_TIME_FILTERS else "",
            "min": normalize_number(value.get("min", "")),
            "max": normalize_number(value.get("max", "")),
            "keyword": keyword,
            "priceDisplayMode": price_display_mode,
            "sortField": sort_field,
            "sortOrder": sort_order,
        }

    def _normalize_alert_stock_status(self, value) -> str:
        status = str(value or "any").strip()
        allowed = {"any", "available", "in_stock", "low_stock", "out_of_stock"}
        return status if status in allowed else "any"

    def _normalize_alert_price_mode(self, value) -> str:
        mode = str(value or "price").strip()
        return mode if mode in {"price", "unitPrice"} else "price"

    def _settings_alert_id(self, keyword: str, target_price: float, index: int) -> str:
        raw = f"{keyword}|{target_price}|{index}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]

    def _find_url_entry(self, url: str) -> Optional[Dict]:
        normalized_url = self._normalize_url(url)
        return next((entry for entry in self.data["urls"] if entry["url"] == normalized_url), None)

    def _legacy_source_product_id(self, product: Dict) -> str:
        raw = f"{product.get('source', '')}|{product.get('name', '')}|{product.get('price', '')}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]
    
    def save(self):
        """保存数据"""
        with self._lock:
            directory = os.path.dirname(os.path.abspath(self.filepath)) or "."
            os.makedirs(directory, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(
                prefix=f".{os.path.basename(self.filepath)}.",
                suffix=".tmp",
                dir=directory,
                text=True,
            )
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                    f.write("\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp_path, self.filepath)
            finally:
                if os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass

    def get_storage_status(self) -> Dict:
        with self._lock:
            return {
                "loadError": self.last_load_error,
                "backupPath": self.last_backup_path,
                "urlCount": len(self.data.get("urls", [])),
                "productCount": len(self.data.get("products", [])),
            }

    def get_settings(self) -> Dict:
        with self._lock:
            settings = self._normalize_settings(self.data.get("settings", {}))
            return {
                "autoRefreshMinutes": settings["autoRefreshMinutes"],
                "refreshConcurrency": settings["refreshConcurrency"],
                "desktopAlertEnabled": settings["desktopAlertEnabled"],
                "rememberProductFiltersEnabled": settings["rememberProductFiltersEnabled"],
                "storedProductFilters": settings["storedProductFilters"].copy(),
                "randomizeRefreshInterval": settings["randomizeRefreshInterval"],
                "batchRefreshEnabled": settings["batchRefreshEnabled"],
                "failureBackoffEnabled": settings["failureBackoffEnabled"],
                "pauseOnVerificationEnabled": settings["pauseOnVerificationEnabled"],
                "priceAlerts": [alert.copy() for alert in settings["priceAlerts"]],
            }

    def update_settings(self, settings: Dict) -> Dict:
        with self._lock:
            normalized = self._normalize_settings(settings)
            self.data["settings"] = normalized
            self.save()
            return self.get_settings()

    def update_url(self, old_url: str, new_url: str, name: str) -> tuple[bool, str]:
        with self._lock:
            normalized_old_url = self._normalize_url(old_url)
            normalized_new_url = self._normalize_url(new_url)
            entry = self._find_url_entry(normalized_old_url)
            if not entry:
                return False, "来源不存在"
            if normalized_old_url != normalized_new_url and self._find_url_entry(normalized_new_url):
                return False, "该网址已存在"
            entry["url"] = normalized_new_url
            entry["name"] = name.strip()
            for product in self.data["products"]:
                if self._normalize_url(product.get("source")) == normalized_old_url:
                    product["source"] = normalized_new_url
            self.save()
            return True, ""
    
    def add_url(self, url: str, name: str = "") -> bool:
        """添加监控网址"""
        with self._lock:
            normalized_url = self._normalize_url(url)
            entry = self._find_url_entry(normalized_url)
            if entry:
                if name.strip():
                    entry["name"] = name.strip()
                    self.save()
                return False
            self.data["urls"].insert(0, {
                "url": url,
                "name": name.strip(),
                "lastRefreshTime": "",
                "refreshStatus": "idle",
                "lastError": "",
                "lastScrapeStrategy": "",
                "refreshFailCount": 0,
                "pauseUntil": "",
                "pauseReason": "",
            })
            self.save()
            return True
    
    def remove_url(self, url: str):
        """删除监控网址及关联商品"""
        self.remove_urls([url])

    def remove_urls(self, urls: List[str]) -> int:
        """批量删除监控网址及关联商品，返回实际删除数量。"""
        with self._lock:
            targets = {self._normalize_url(url) for url in urls if self._normalize_url(url)}
            if not targets:
                return 0

            before_count = len(self.data["urls"])
            self.data["urls"] = [entry for entry in self.data["urls"] if entry["url"] not in targets]
            removed = before_count - len(self.data["urls"])
            if removed:
                self.data["products"] = [p for p in self.data["products"] if p.get("source") not in targets]
                self.save()
            return removed

    def set_url_name(self, url: str, name: str):
        """设置监控网址的自定义名称。"""
        with self._lock:
            entry = self._find_url_entry(url)
            if entry:
                entry["name"] = name.strip()
                self.save()

    def update_url_status(self, url: str, status: str, error: str = ""):
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return
            entry["refreshStatus"] = status
            entry["lastError"] = error.strip()
            if status == "success":
                entry["lastRefreshTime"] = datetime.now().isoformat()
            self.save()

    def get_url_refresh_meta(self, url: str) -> Dict:
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return {
                    "refreshFailCount": 0,
                    "pauseUntil": "",
                    "pauseReason": "",
                    "lastScrapeStrategy": "",
                }
            return {
                "refreshFailCount": max(0, int(entry.get("refreshFailCount", 0) or 0)),
                "pauseUntil": str(entry.get("pauseUntil", "")).strip(),
                "pauseReason": str(entry.get("pauseReason", "")).strip(),
                "lastScrapeStrategy": str(entry.get("lastScrapeStrategy", "")).strip(),
            }

    def mark_refresh_success(self, url: str):
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return
            entry["refreshFailCount"] = 0
            entry["pauseUntil"] = ""
            entry["pauseReason"] = ""
            self.save()

    def mark_refresh_failure(self, url: str, error: str, pause_until: str = "", pause_reason: str = "") -> int:
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return 0
            fail_count = max(0, int(entry.get("refreshFailCount", 0) or 0)) + 1
            entry["refreshFailCount"] = fail_count
            entry["lastError"] = str(error or "").strip()
            entry["pauseUntil"] = str(pause_until or "").strip()
            entry["pauseReason"] = str(pause_reason or "").strip()
            self.save()
            return fail_count

    def is_url_paused(self, url: str) -> bool:
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return False
            pause_until = str(entry.get("pauseUntil", "")).strip()
            if not pause_until:
                return False
            try:
                return datetime.now() < datetime.fromisoformat(pause_until)
            except ValueError:
                entry["pauseUntil"] = ""
                entry["pauseReason"] = ""
                self.save()
                return False

    def get_refreshable_urls(self) -> List[str]:
        with self._lock:
            now = datetime.now()
            urls = []
            changed = False
            for entry in self.data["urls"]:
                pause_until = str(entry.get("pauseUntil", "")).strip()
                if pause_until:
                    try:
                        paused = now < datetime.fromisoformat(pause_until)
                    except ValueError:
                        paused = False
                    if paused:
                        continue
                    entry["pauseUntil"] = ""
                    entry["pauseReason"] = ""
                    if entry.get("refreshStatus") == "paused":
                        entry["refreshStatus"] = "idle"
                    changed = True
                urls.append(entry["url"])
            if changed:
                self.save()
            return urls

    def get_url_strategy(self, url: str) -> str:
        with self._lock:
            entry = self._find_url_entry(url)
            return entry.get("lastScrapeStrategy", "") if entry else ""

    def set_url_strategy(self, url: str, strategy: str):
        with self._lock:
            entry = self._find_url_entry(url)
            if not entry:
                return
            if entry.get("lastScrapeStrategy", "") == strategy:
                return
            entry["lastScrapeStrategy"] = strategy
            self.save()

    def get_url_display(self, url: str) -> str:
        with self._lock:
            entry = self._find_url_entry(url)
            if entry and entry.get("name"):
                return entry["name"]
            return url

    def get_url_status(self, url: str) -> str:
        with self._lock:
            entry = self._find_url_entry(url)
            return entry.get("refreshStatus", "idle") if entry else "idle"

    def count_products_for_url(self, url: str) -> int:
        with self._lock:
            normalized_url = self._normalize_url(url)
            return sum(1 for product in self.data["products"] if self._normalize_url(product.get("source")) == normalized_url)

    def get_source_options(self) -> List[Dict]:
        with self._lock:
            return [
                {
                    "url": entry["url"],
                    "label": self.get_url_display(entry["url"]),
                    "count": self.count_products_for_url(entry["url"]),
                }
                for entry in self.data["urls"]
            ]
    
    def add_products(self, products: List[Dict]):
        """添加商品数据"""
        with self._lock:
            self.data["products"].extend(products)
            self.save()
    
    def replace_products_for_url(self, url: str, products: List[Dict]) -> bool:
        """替换指定网址的商品数据，保留网址本身。"""
        with self._lock:
            normalized_url = self._normalize_url(url)
            normalized_products = []
            for product in products:
                normalized = product.copy()
                normalized["source"] = normalized_url
                normalized_products.append(normalized)
            existing = [p for p in self.data["products"] if self._normalize_url(p.get("source")) == normalized_url]
            if self._product_snapshots(existing) == self._product_snapshots(normalized_products):
                return False
            self.data["products"] = [p for p in self.data["products"] if self._normalize_url(p.get("source")) != normalized_url]
            self.data["products"].extend(normalized_products)
            self.save()
            return True

    def _product_snapshots(self, products: List[Dict]) -> List[tuple]:
        return sorted(
            (
                str(product.get("sourceProductId") or product.get("id") or ""),
                str(product.get("name", "")),
                self._number_snapshot(product.get("price")),
                str(product.get("status", "")),
                str(product.get("source", "")),
            )
            for product in products
        )

    def _number_snapshot(self, value) -> float:
        try:
            return round(float(value or 0), 2)
        except (TypeError, ValueError):
            return 0.0

    def clear_products_for_url(self, url: str):
        """删除指定网址下的全部商品。"""
        with self._lock:
            normalized_url = self._normalize_url(url)
            self.data["products"] = [p for p in self.data["products"] if self._normalize_url(p.get("source")) != normalized_url]
            self.save()

    def export_url_csv_text(self) -> str:
        with self._lock:
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(["name", "url", "product_count", "refresh_status", "last_refresh_time", "last_error"])
            for entry in self.data["urls"]:
                url = entry["url"]
                writer.writerow([
                    entry.get("name", ""),
                    url,
                    self.count_products_for_url(url),
                    entry.get("refreshStatus", "idle"),
                    entry.get("lastRefreshTime", ""),
                    entry.get("lastError", ""),
                ])
            return output.getvalue()

    def _parse_import_row(self, row: List[str]) -> tuple[str, str]:
        cells = [str(cell).strip().lstrip("\ufeff") for cell in row]
        if not any(cells):
            return "", ""

        url_index = next(
            (idx for idx, cell in enumerate(cells) if cell.startswith(("http://", "https://"))),
            -1,
        )
        if url_index < 0:
            return "", ""

        url = cells[url_index]
        if url_index == 0:
            name = cells[1] if len(cells) > 1 else ""
        else:
            name = cells[0]
        return name, url

    def import_urls_from_text(self, text: str, url_validator: Optional[Callable[[str], bool]] = None) -> int:
        added = 0
        for line in text.splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line or line.startswith("#"):
                continue

            if "," in line:
                parts = next(csv.reader([line]))
                name, url = self._parse_import_row(parts)
            elif "\t" in line:
                name, url = self._parse_import_row(line.split("\t"))
            else:
                name, url = "", line

            if not url.startswith(("http://", "https://")):
                continue
            if url_validator and not url_validator(url):
                continue
            if self.add_url(url, name):
                added += 1
        return added
    
    def get_urls(self) -> List[str]:
        with self._lock:
            return [entry["url"] for entry in self.data["urls"]]

    def get_url_items(self) -> List[Dict]:
        with self._lock:
            return [entry.copy() for entry in self.data["urls"]]
    
    def get_products(self) -> List[Dict]:
        with self._lock:
            return self.data["products"].copy()
    
    def clear_all(self):
        """清空所有数据"""
        with self._lock:
            self.data = {"urls": [], "products": [], "settings": DEFAULT_SETTINGS.copy()}
            self.save()


# ==================== 网页抓取 ====================
