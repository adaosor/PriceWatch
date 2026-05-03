# -*- coding: utf-8 -*-
"""Monitor data persistence, import, and export."""

from datetime import datetime
import csv
import hashlib
import io
import json
import os
from threading import RLock
from typing import Dict, List, Optional

from models import DATA_FILE

class DataManager:
    """数据持久化管理（JSON存储）"""
    
    def __init__(self, filepath: str = DATA_FILE):
        self.filepath = filepath
        self._lock = RLock()
        self.data = self._normalize_data(self._load())
    
    def _load(self) -> Dict:
        """加载数据"""
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, 'r', encoding='utf-8-sig') as f:
                    return json.load(f)
            except:
                pass
        return {"urls": [], "products": []}

    def _normalize_data(self, data: Dict) -> Dict:
        """兼容旧版 urls 字符串列表，并升级为可保存自定义名称的结构。"""
        data.setdefault("urls", [])
        data.setdefault("products", [])

        normalized_urls = []
        seen = set()
        for entry in data["urls"]:
            if isinstance(entry, dict):
                url = str(entry.get("url", "")).strip()
                name = str(entry.get("name", "")).strip()
                last_refresh = str(entry.get("lastRefreshTime", "")).strip()
                status = str(entry.get("refreshStatus", "")).strip() or "idle"
                last_error = str(entry.get("lastError", "")).strip()
            else:
                url = str(entry).strip()
                name = ""
                last_refresh = ""
                status = "idle"
                last_error = ""
            if not url or url in seen:
                continue
            seen.add(url)
            normalized_urls.append({
                "url": url,
                "name": name,
                "lastRefreshTime": last_refresh,
                "refreshStatus": status,
                "lastError": last_error,
            })

        data["urls"] = normalized_urls
        for product in data["products"]:
            if "sourceProductId" not in product:
                product["sourceProductId"] = self._legacy_source_product_id(product)
        return data

    def _find_url_entry(self, url: str) -> Optional[Dict]:
        return next((entry for entry in self.data["urls"] if entry["url"] == url), None)

    def _legacy_source_product_id(self, product: Dict) -> str:
        raw = f"{product.get('source', '')}|{product.get('name', '')}|{product.get('price', '')}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]
    
    def save(self):
        """保存数据"""
        with self._lock:
            with open(self.filepath, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
    
    def add_url(self, url: str, name: str = "") -> bool:
        """添加监控网址"""
        with self._lock:
            entry = self._find_url_entry(url)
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
            })
            self.save()
            return True
    
    def remove_url(self, url: str):
        """删除监控网址及关联商品"""
        with self._lock:
            self.data["urls"] = [entry for entry in self.data["urls"] if entry["url"] != url]
            self.data["products"] = [p for p in self.data["products"] if p["source"] != url]
            self.save()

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
            return sum(1 for product in self.data["products"] if product.get("source") == url)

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
    
    def replace_products_for_url(self, url: str, products: List[Dict]):
        """替换指定网址的商品数据，保留网址本身。"""
        with self._lock:
            self.data["products"] = [p for p in self.data["products"] if p["source"] != url]
            self.data["products"].extend(products)
            self.save()

    def clear_products_for_url(self, url: str):
        """删除指定网址下的全部商品。"""
        with self._lock:
            self.data["products"] = [p for p in self.data["products"] if p["source"] != url]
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

    def import_urls_from_text(self, text: str) -> int:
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
            self.data = {"urls": [], "products": []}
            self.save()


# ==================== 网页抓取 ====================
