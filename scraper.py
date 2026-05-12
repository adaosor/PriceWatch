# -*- coding: utf-8 -*-
"""Product page scraping and parsing."""

import asyncio
import gzip
import hashlib
import json
import re
import socket
import time
import zlib
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from typing import Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

class ProductScraper:
    """从商品页 HTML/JSON 中提取商品名称、价格和库存状态。"""

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    RETRY_COUNT = 3
    RETRY_BACKOFF_SECONDS = 0.8
    TRANSIENT_HTTP_CODES = {408, 429, 500, 502, 503, 504}

    PRICE_RE = re.compile(r"(?:¥|￥|价格|售价|price|amount|money)\s*[:：]?\s*(\d+(?:\.\d{1,2})?)", re.I)
    JSON_OBJECT_RE = re.compile(r"\{[^{}]*(?:price|amount|money|库存|stock|status)[^{}]*\}", re.I)

    @staticmethod
    async def scrape(url: str) -> List[Dict]:
        return await asyncio.to_thread(ProductScraper._scrape_sync, url)

    @staticmethod
    def _scrape_sync(url: str, preferred_strategy: str = "") -> List[Dict]:
        products, _strategy = ProductScraper.scrape_with_strategy(url, preferred_strategy)
        return products

    @staticmethod
    def scrape_with_strategy(url: str, preferred_strategy: str = "") -> tuple[List[Dict], str]:
        strategies = ["shop_api", "storefront_api", "getacc_shop", "dujiao_next", "html"]
        if preferred_strategy in strategies:
            strategies = [preferred_strategy] + [name for name in strategies if name != preferred_strategy]

        for strategy in strategies:
            products = ProductScraper._scrape_by_strategy(strategy, url)
            if products is not None:
                return ProductScraper._dedupe_products(products), strategy
        return [], "html"

    @staticmethod
    def _scrape_by_strategy(strategy: str, url: str) -> Optional[List[Dict]]:
        if strategy == "shop_api":
            return ProductScraper._scrape_shop_api(url)
        if strategy == "storefront_api":
            return ProductScraper._scrape_storefront_api(url)
        if strategy == "getacc_shop":
            return ProductScraper._scrape_getacc_shop(url)
        if strategy == "dujiao_next":
            return ProductScraper._scrape_dujiao_next(url)
        if strategy != "html":
            return None
        html = ProductScraper._fetch(url)
        products = ProductScraper._parse_json_like_products(html, url)
        if not products:
            products = ProductScraper._parse_text_products(html, url)
        return products

    @staticmethod
    def _scrape_storefront_api(url: str) -> Optional[List[Dict]]:
        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        try:
            result = ProductScraper._get_json(f"{base_url}/api/storefront/products", url, timeout=10)
        except RuntimeError:
            return None

        if not isinstance(result, list):
            return None

        products = []
        for item in result:
            if isinstance(item, dict):
                products.append(ProductScraper._make_storefront_product(url, len(products), item))
        return ProductScraper._dedupe_products(products)

    @staticmethod
    def _make_storefront_product(url: str, index: int, item: Dict) -> Dict:
        stock = ProductScraper._number_from_value(item.get("availableStock"))
        available = item.get("available")
        if available is False or stock == 0:
            status = "out-stock"
        elif stock is not None and stock <= 5:
            status = "low"
        else:
            status = "in-stock"

        now = datetime.now().isoformat()
        source_product_id = str(item.get("id") or item.get("slug") or index)
        return {
            "id": f"{url}_{source_product_id}",
            "sourceProductId": source_product_id,
            "name": ProductScraper._clean_text(item.get("name") or f"商品 {index + 1}"),
            "price": round(float(item.get("price") or 0), 2),
            "status": status,
            "source": url,
            "updateTime": now,
        }

    @staticmethod
    def _scrape_shop_api(url: str) -> Optional[List[Dict]]:
        parsed = urlparse(url)
        token_match = re.search(r"/shop/([^/?#]+)", parsed.path)
        if not token_match:
            return None

        token = token_match.group(1)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        products = []
        categories = ProductScraper._post_json(
            f"{base_url}/shopApi/Shop/categoryList",
            {"token": token, "goods_type": "card", "category_key": None},
            url,
        )
        if categories.get("code") != 1:
            raise RuntimeError(categories.get("msg") or "店铺分类接口请求失败")

        category_ids = [item.get("id") for item in categories.get("data", []) if item.get("id") is not None]
        if 0 in category_ids:
            category_ids = [0]

        for category_id in category_ids or [0]:
            page_no = 1
            while True:
                payload = {
                    "token": token,
                    "keywords": "",
                    "category_id": category_id,
                    "goods_type": "card",
                    "current": page_no,
                    "pageSize": 100,
                }
                result = ProductScraper._post_json(f"{base_url}/shopApi/Shop/goodsList", payload, url)
                if result.get("code") != 1:
                    raise RuntimeError(result.get("msg") or "店铺商品接口请求失败")

                items = result.get("data", {}).get("list", [])
                for item in items:
                    products.append(ProductScraper._make_shop_api_product(url, len(products), item))

                if len(items) < payload["pageSize"]:
                    break
                page_no += 1

        return ProductScraper._dedupe_products(products)

    @staticmethod
    def _post_json(url: str, payload: Dict, referer: str) -> Dict:
        cookies = []
        raw = ""
        for _ in range(2):
            raw, response_cookies = ProductScraper._post_raw(url, payload, referer, cookies)
            cookies.extend(response_cookies)
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                challenge_cookie = ProductScraper._make_acw_sc_cookie(raw)
                if challenge_cookie and challenge_cookie not in cookies:
                    cookies.append(challenge_cookie)
                    continue
                raise RuntimeError("接口返回不是有效 JSON，可能被网站风控拦截")

        raise RuntimeError("接口返回不是有效 JSON，可能被网站风控拦截")

    @staticmethod
    def _post_raw(url: str, payload: Dict, referer: str, cookies: List[str]) -> tuple[str, List[str]]:
        data = json.dumps(payload).encode("utf-8")
        headers = {
            **ProductScraper.HEADERS,
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Accept-Encoding": "identity",
                "Origin": ProductScraper._origin_from_url(referer),
            "Referer": referer,
        }
        if cookies:
            headers["Cookie"] = "; ".join(cookies)

        request = Request(
            url,
            data=data,
            headers=headers,
            method="POST",
        )
        try:
            raw_bytes, headers = ProductScraper._open_with_retries(request, 15, "接口请求失败")
            raw_bytes = ProductScraper._decode_body(raw_bytes, headers)
            raw = ProductScraper._decode_response(raw_bytes, headers.get_content_charset())
            response_cookies = []
            for cookie_header in headers.get_all("Set-Cookie", []):
                response_cookies.append(cookie_header.split(";", 1)[0])
            return raw, response_cookies
        except HTTPError as ex:
            raise RuntimeError(f"HTTP {ex.code}: 接口请求失败")
        except URLError as ex:
            raise RuntimeError(f"网络错误: {ex.reason}")

    @staticmethod
    def _origin_from_url(url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}"

    @staticmethod
    def _decode_response(raw_bytes: bytes, charset: Optional[str]) -> str:
        encodings = [charset, "utf-8", "gb18030"]
        for encoding in encodings:
            if not encoding:
                continue
            try:
                return raw_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="ignore")

    @staticmethod
    def _make_acw_sc_cookie(html: str) -> Optional[str]:
        match = re.search(r"arg1=['\"]([0-9A-Fa-f]{40})['\"]", html)
        if not match:
            return None

        arg1 = match.group(1)
        key = "3000176000856006061501533003690027800375"
        box = [
            0x0f, 0x23, 0x1d, 0x18, 0x21, 0x10, 0x01, 0x26, 0x0a, 0x09,
            0x13, 0x1f, 0x28, 0x1b, 0x16, 0x17, 0x19, 0x0d, 0x06, 0x0b,
            0x27, 0x12, 0x14, 0x08, 0x0e, 0x15, 0x20, 0x1a, 0x02, 0x1e,
            0x07, 0x04, 0x11, 0x05, 0x03, 0x1c, 0x22, 0x25, 0x0c, 0x24,
        ]
        unsboxed = [""] * len(arg1)
        for index, char in enumerate(arg1):
            for target_index, box_value in enumerate(box):
                if box_value == index + 1:
                    unsboxed[target_index] = char
                    break

        value = "".join(
            f"{int(key[i:i + 2], 16) ^ int(''.join(unsboxed)[i:i + 2], 16):02x}"
            for i in range(0, len(key), 2)
        )
        return f"acw_sc__v2={value}"

    @staticmethod
    def _make_shop_api_product(url: str, index: int, item: Dict) -> Dict:
        extend = item.get("extend") or {}
        stock_count = ProductScraper._number_from_value(extend.get("stock_count"))
        show_stock_type = ProductScraper._number_from_value(extend.get("show_stock_type"))
        if stock_count == 0:
            status = "out-stock"
        elif stock_count is not None and stock_count <= 5 and show_stock_type != 0:
            status = "low"
        else:
            status = "in-stock"

        now = datetime.now().isoformat()
        source_product_id = str(item.get("goods_key") or item.get("id") or index)
        return {
            "id": f"{url}_{source_product_id}",
            "sourceProductId": source_product_id,
            "name": ProductScraper._clean_text(item.get("name") or f"商品 {index + 1}"),
            "price": round(float(item.get("price") or 0), 2),
            "status": status,
            "source": url,
            "updateTime": now,
        }

    @staticmethod
    def _scrape_getacc_shop(url: str) -> Optional[List[Dict]]:
        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        try:
            result = ProductScraper._get_json(f"{base_url}/user/api/index/commodity", url)
        except RuntimeError:
            return None
        if result.get("code") != 200:
            return None

        products = []
        for item in result.get("data", []):
            products.append(ProductScraper._make_getacc_product(url, len(products), item))
        return ProductScraper._dedupe_products(products)

    @staticmethod
    def _scrape_dujiao_next(url: str) -> Optional[List[Dict]]:
        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        products = []
        page = 1
        page_size = 100

        while True:
            try:
                result = ProductScraper._get_json(
                    f"{base_url}/api/v1/public/products?page={page}&page_size={page_size}",
                    url,
                    timeout=15,
                )
            except RuntimeError:
                return None if page == 1 else ProductScraper._dedupe_products(products)

            if result.get("status_code") != 0:
                return None if page == 1 else ProductScraper._dedupe_products(products)

            items = result.get("data", [])
            if not isinstance(items, list):
                return None if page == 1 else ProductScraper._dedupe_products(products)

            for item in items:
                if isinstance(item, dict):
                    products.extend(ProductScraper._make_dujiao_next_products(url, item))

            pagination = result.get("pagination") or {}
            total_page = int(ProductScraper._number_from_value(pagination.get("total_page")) or 1)
            if page >= total_page or len(items) < page_size:
                break
            page += 1

        return ProductScraper._dedupe_products(products)

    @staticmethod
    def _get_json(url: str, referer: str, timeout: int = 25) -> Dict:
        request = Request(
            url,
            headers={
                **ProductScraper.HEADERS,
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Accept-Encoding": "identity",
                "Connection": "close",
                "Referer": referer,
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        try:
            raw_bytes, headers = ProductScraper._open_with_retries(request, timeout, "接口请求失败")
            raw_bytes = ProductScraper._decode_body(raw_bytes, headers)
            raw = ProductScraper._decode_response(raw_bytes, headers.get_content_charset())
            return json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError("接口返回不是有效 JSON")
        except HTTPError as ex:
            raise RuntimeError(f"HTTP {ex.code}: 接口请求失败")
        except URLError as ex:
            raise RuntimeError(f"网络错误: {ex.reason}")

    @staticmethod
    def _make_getacc_product(url: str, index: int, item: Dict) -> Dict:
        stock = ProductScraper._number_from_value(item.get("stock"))
        stock_state = ProductScraper._number_from_value(item.get("stock_state"))
        if stock == 0 or stock_state == 0:
            status = "out-stock"
        elif stock is not None and stock <= 5:
            status = "low"
        else:
            status = "in-stock"

        now = datetime.now().isoformat()
        source_product_id = str(item.get("id") or item.get("goods_key") or index)
        return {
            "id": f"{url}_{source_product_id}",
            "sourceProductId": source_product_id,
            "name": ProductScraper._clean_text(item.get("name") or f"商品 {index + 1}"),
            "price": round(float(item.get("user_price") or item.get("price") or 0), 2),
            "status": status,
            "source": url,
            "updateTime": now,
        }

    @staticmethod
    def _make_dujiao_next_products(url: str, item: Dict) -> List[Dict]:
        title = item.get("title") or {}
        base_name = ProductScraper._clean_text(
            title.get("zh-CN") or title.get("zh-TW") or title.get("en-US") or item.get("slug") or "商品"
        )
        product_id = str(item.get("id") or item.get("slug") or base_name)
        now = datetime.now().isoformat()

        def sku_status(sku: Dict) -> str:
            stock = ProductScraper._number_from_value(sku.get("auto_stock_available"))
            sold_out = item.get("is_sold_out")
            stock_status = str(sku.get("stock_status") or item.get("stock_status") or "").strip().lower()
            if sold_out is True or stock_status == "out_of_stock" or stock == 0:
                return "out-stock"
            if stock is not None and stock <= 5:
                return "low"
            return "in-stock"

        products = []
        skus = item.get("skus") if isinstance(item.get("skus"), list) else []
        if skus:
            for sku_index, sku in enumerate(skus):
                if not isinstance(sku, dict):
                    continue
                spec_values = sku.get("spec_values") or {}
                spec_name = ProductScraper._clean_text(
                    spec_values.get("zh-CN") or spec_values.get("zh-TW") or spec_values.get("en-US") or sku.get("sku_code") or ""
                )
                name = ProductScraper._clean_text(f"{base_name} {spec_name}") if spec_name else base_name
                source_product_id = str(sku.get("id") or sku.get("sku_code") or f"{product_id}_{sku_index}")
                price = round(float(sku.get("price_amount") or item.get("price_amount") or 0), 2)
                products.append({
                    "id": f"{url}_{source_product_id}",
                    "sourceProductId": source_product_id,
                    "name": name,
                    "price": price,
                    "status": sku_status(sku),
                    "source": url,
                    "updateTime": now,
                })
            return products

        stock_status = str(item.get("stock_status") or "").strip().lower()
        stock = ProductScraper._number_from_value(item.get("auto_stock_available"))
        if item.get("is_sold_out") is True or stock_status == "out_of_stock" or stock == 0:
            status = "out-stock"
        elif stock is not None and stock <= 5:
            status = "low"
        else:
            status = "in-stock"
        return [{
            "id": f"{url}_{product_id}",
            "sourceProductId": product_id,
            "name": base_name,
            "price": round(float(item.get("price_amount") or 0), 2),
            "status": status,
            "source": url,
            "updateTime": now,
        }]

    @staticmethod
    def _fetch(url: str) -> str:
        request = Request(url, headers=ProductScraper.HEADERS)
        try:
            raw, headers = ProductScraper._open_with_retries(request, 15, "无法访问页面")
            raw = ProductScraper._decode_body(raw, headers)
            charset = headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="ignore")
        except HTTPError as ex:
            raise RuntimeError(f"HTTP {ex.code}: 无法访问页面")
        except URLError as ex:
            raise RuntimeError(f"网络错误: {ex.reason}")
        except Exception as ex:
            raise RuntimeError(f"请求失败: {ex}")

    @staticmethod
    def _open_with_retries(request: Request, timeout: int, failure_label: str):
        last_error = ""
        for attempt in range(ProductScraper.RETRY_COUNT):
            try:
                return ProductScraper._open_with_urllib(request, timeout)
            except HTTPError as ex:
                last_error = f"HTTP {ex.code}: {failure_label}"
                if ex.code not in ProductScraper.TRANSIENT_HTTP_CODES:
                    raise RuntimeError(last_error)
            except (URLError, TimeoutError, socket.timeout) as ex:
                reason = getattr(ex, "reason", ex)
                last_error = f"network error: {reason}"
            except RuntimeError as ex:
                last_error = str(ex)
                if not ProductScraper._is_transient_runtime_error(last_error):
                    raise

            if attempt < ProductScraper.RETRY_COUNT - 1:
                time.sleep(ProductScraper.RETRY_BACKOFF_SECONDS * (attempt + 1))

        raise RuntimeError(f"{last_error}，已重试 {ProductScraper.RETRY_COUNT} 次")

    @staticmethod
    def _open_with_urllib(request: Request, timeout: int):
        with urlopen(request, timeout=timeout) as response:
            return response.read(), response.headers

    @staticmethod
    def _is_transient_runtime_error(message: str) -> bool:
        lowered = message.lower()
        return "network error" in lowered or "网络错误" in message or any(f"HTTP {code}" in message for code in ProductScraper.TRANSIENT_HTTP_CODES)

    @staticmethod
    def _decode_body(raw_bytes: bytes, headers) -> bytes:
        encoding = (headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip" or raw_bytes.startswith(b"\x1f\x8b"):
            return gzip.decompress(raw_bytes)
        if encoding == "deflate":
            return zlib.decompress(raw_bytes)
        return raw_bytes

    @staticmethod
    def _parse_json_like_products(html: str, url: str) -> List[Dict]:
        products = []
        seen = set()
        normalized = html.replace("\\/", "/")
        for match in ProductScraper.JSON_OBJECT_RE.finditer(normalized):
            text = unescape(match.group(0))
            name = ProductScraper._find_json_value(text, ["name", "title", "goods_name", "product_name", "商品名称", "商品"])
            price = ProductScraper._find_price(text)
            if not name or price is None:
                continue
            status_text = ProductScraper._find_json_value(text, ["status", "stock", "库存", "state", "库存状态"]) or text
            key = (name, price)
            if key in seen:
                continue
            seen.add(key)
            products.append(ProductScraper._make_product(url, len(products), name, price, status_text))
        return products

    @staticmethod
    def _parse_text_products(html: str, url: str) -> List[Dict]:
        text = ProductScraper._html_to_text(html)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        products = []
        seen = set()

        for idx, line in enumerate(lines):
            price = ProductScraper._find_price(line)
            if price is None:
                continue

            context = " ".join(lines[max(0, idx - 2):idx + 3])
            name = ProductScraper._guess_name(lines, idx)
            if not name:
                continue

            key = (name, price)
            if key in seen:
                continue
            seen.add(key)
            products.append(ProductScraper._make_product(url, len(products), name, price, context))

        return products

    @staticmethod
    def _html_to_text(html: str) -> str:
        class TextExtractor(HTMLParser):
            def __init__(self):
                super().__init__()
                self.parts = []

            def handle_data(self, data):
                data = data.strip()
                if data:
                    self.parts.append(data)

        cleaned = re.sub(r"<script\b[^>]*>.*?</script>", " ", html, flags=re.I | re.S)
        cleaned = re.sub(r"<style\b[^>]*>.*?</style>", " ", cleaned, flags=re.I | re.S)
        parser = TextExtractor()
        parser.feed(cleaned)
        return "\n".join(unescape(part) for part in parser.parts)

    @staticmethod
    def _find_json_value(text: str, keys: List[str]) -> Optional[str]:
        for key in keys:
            pattern = rf'["\']?{re.escape(key)}["\']?\s*[:：]\s*["\']([^"\']{{1,100}})["\']'
            match = re.search(pattern, text, re.I)
            if match:
                value = ProductScraper._clean_text(match.group(1))
                if value:
                    return value
        return None

    @staticmethod
    def _find_price(text: str) -> Optional[float]:
        match = ProductScraper.PRICE_RE.search(text)
        if not match:
            match = re.search(r"(?:¥|￥)\s*(\d+(?:\.\d{1,2})?)", text)
        if not match:
            return None
        try:
            return round(float(match.group(1)), 2)
        except ValueError:
            return None

    @staticmethod
    def _guess_name(lines: List[str], price_line_index: int) -> Optional[str]:
        bad_words = ("价格", "售价", "库存", "状态", "购买", "提交", "支付", "price", "stock")
        candidates = lines[max(0, price_line_index - 3):price_line_index + 1]
        for candidate in reversed(candidates):
            candidate = ProductScraper._clean_text(ProductScraper.PRICE_RE.sub("", candidate))
            if not candidate or len(candidate) < 2 or len(candidate) > 80:
                continue
            if any(word.lower() in candidate.lower() for word in bad_words):
                continue
            return candidate
        return None

    @staticmethod
    def _status_from_text(text: str) -> str:
        lowered = text.lower()
        if any(word in lowered for word in ["缺货", "售罄", "无货", "out of stock", "sold out", "out-stock"]):
            return "out-stock"
        if any(word in lowered for word in ["紧张", "少量", "low", "即将售罄"]):
            return "low"
        return "in-stock"

    @staticmethod
    def _make_product(url: str, index: int, name: str, price: float, status_text: str) -> Dict:
        now = datetime.now().isoformat()
        clean_name = ProductScraper._clean_text(name)
        source_product_id = hashlib.md5(f"{url}|{clean_name}|{price}".encode("utf-8")).hexdigest()[:16]
        return {
            "id": f"{url}_{source_product_id}",
            "sourceProductId": source_product_id,
            "name": clean_name,
            "price": price,
            "status": ProductScraper._status_from_text(status_text),
            "source": url,
            "updateTime": now
        }

    @staticmethod
    def _clean_text(text: str) -> str:
        return re.sub(r"\s+", " ", unescape(str(text))).strip(" -_｜|:：")

    @staticmethod
    def _dedupe_products(products: List[Dict]) -> List[Dict]:
        result = []
        seen = set()
        for product in products:
            key = (product["source"], product.get("sourceProductId") or product["name"])
            if key in seen:
                continue
            seen.add(key)
            result.append(product)
        return result

    @staticmethod
    def _number_from_value(value):
        if value is None or value == "":
            return None
        if isinstance(value, (int, float)):
            return value
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return None


# ==================== 主应用 ====================
