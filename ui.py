# -*- coding: utf-8 -*-
"""Flet user interface."""

from datetime import datetime, timedelta
import asyncio
import os
from typing import List

import flet as ft
from flet.controls.material.icons import Icons

from data_manager import DataManager
from models import APP_TITLE, LOG_DIR, LOG_RETENTION_DAYS, PRODUCT_PAGE_SIZE, SCRAPER_LOG_PREFIX, URL_EXPORT_FILE
from scraper import ProductScraper

PRIMARY_COLOR = ft.Colors.BLUE
SECONDARY_COLOR = ft.Colors.BLUE_GREY


def cleanup_old_logs():
    """Remove scraper log files older than the configured retention period."""
    os.makedirs(LOG_DIR, exist_ok=True)
    cutoff = datetime.now() - timedelta(days=LOG_RETENTION_DAYS)
    prefix = f"{SCRAPER_LOG_PREFIX}-"

    for filename in os.listdir(LOG_DIR):
        if not filename.startswith(prefix) or not filename.endswith(".log"):
            continue
        path = os.path.join(LOG_DIR, filename)
        date_part = filename[len(prefix):-4]
        try:
            log_date = datetime.strptime(date_part, "%Y-%m-%d")
            is_old = log_date < cutoff
        except ValueError:
            is_old = datetime.fromtimestamp(os.path.getmtime(path)) < cutoff
        if is_old:
            try:
                os.remove(path)
            except OSError:
                pass


def log_scrape_failure(url: str, display_name: str, message: str):
    """Append one scrape failure record to the daily log file."""
    cleanup_old_logs()
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, f"{SCRAPER_LOG_PREFIX}-{datetime.now():%Y-%m-%d}.log")
    timestamp = datetime.now().isoformat(timespec="seconds")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {display_name}\n")
        f.write(f"URL: {url}\n")
        f.write(f"ERROR: {message}\n\n")


def main(page: ft.Page):
    # 页面配置
    page.title = APP_TITLE
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 12
    page.bgcolor = ft.Colors.SURFACE_CONTAINER_LOWEST
    page.scroll = ft.ScrollMode.AUTO
    page.window.width = 1600
    page.window.height = 940
    page.window.min_width = 1280
    page.window.min_height = 860
    page.window.maximized = False
    content_height = 700
    
    # 初始化数据
    cleanup_old_logs()
    db = DataManager()
    products = db.get_products()
    
    # 状态变量
    sort_key = ft.Ref[str]()
    sort_asc = {"value": True}
    product_page = {"value": 1}
    url_status_filter = {"value": "全部"}
    header_refs = {
        "sources": ft.Ref[ft.Text](),
        "products": ft.Ref[ft.Text](),
    }
    
    # ==================== UI 组件 ====================
    
    # 顶部工具栏
    def create_toolbar():
        name_input = ft.TextField(
            hint_text="自定义名称（可选）",
            width=180,
            height=44,
            border_radius=8,
            content_padding=ft.Padding.only(left=15),
            on_submit=lambda e: add_url_clicked(e)
        )
        url_input = ft.TextField(
            hint_text="输入商品页面网址，如: https://pay.ldxp.cn/shop/MEDDEX4V",
            expand=True,
            height=44,
            border_radius=8,
            content_padding=ft.Padding.only(left=15),
            on_submit=lambda e: add_url_clicked(e)
        )
        
        def add_url_clicked(e):
            url = url_input.value.strip()
            custom_name = name_input.value.strip()
            if not url:
                show_snackbar("⚠️ 请输入网址", ft.Colors.ORANGE)
                return
            if not url.startswith(("http://", "https://")):
                show_snackbar("⚠️ 网址格式不正确", ft.Colors.RED)
                return
            is_new_url = db.add_url(url, custom_name)
            
            url_input.value = ""
            name_input.value = ""
            url_input.update()
            name_input.update()
            render_url_list()
            update_stats()
            display_name = db.get_url_display(url)
            show_snackbar(f"🔄 正在{'添加并' if is_new_url else ''}抓取: {display_name[:40]}...")
            
            # 异步爬取
            async def scrape_task():
                ok, message = await scrape_and_store_url(url)
                if ok:
                    show_snackbar(f"✅ 抓取成功: {db.count_products_for_url(url)} 个商品", ft.Colors.GREEN)
                else:
                    show_snackbar(f"❌ 抓取失败: {message}", ft.Colors.RED)
            
            page.run_task(scrape_task)
        
        add_btn = ft.Button(
            "添加监控",
            icon=Icons.ADD_LINK,
            bgcolor=PRIMARY_COLOR,
            color=ft.Colors.WHITE,
            height=44,
            on_click=lambda e: add_url_clicked(e)
        )
        
        return ft.Container(
            height=72,
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            bgcolor=ft.Colors.SURFACE,
            border_radius=10,
            content=ft.Row([
                ft.Row([
                    ft.Icon(Icons.MONITOR_HEART, size=24, color=PRIMARY_COLOR),
                    ft.Column([
                        ft.Text(APP_TITLE, size=18, weight=ft.FontWeight.BOLD, color=PRIMARY_COLOR),
                        ft.Row([
                            ft.Text(f"{len(db.get_urls())} 个来源", ref=header_refs["sources"], size=11, color=ft.Colors.ON_SURFACE),
                            ft.Text(f"{len(products)} 个商品", ref=header_refs["products"], size=11, color=ft.Colors.ON_SURFACE),
                        ], spacing=10),
                    ], spacing=2, tight=True),
                ], spacing=10, width=245),
                ft.Row([
                    name_input,
                    url_input,
                    add_btn,
                ], spacing=10, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )
    
    # 左侧网址管理面板
    url_list_container = ft.Ref[ft.Column]()

    def open_external_url(url: str):
        async def launch_task():
            try:
                await page.launch_url(url)
            except Exception as ex:
                show_snackbar(f"❌ 打开失败: {str(ex)}", ft.Colors.RED)

        page.run_task(launch_task)

    def open_app_dialog(dialog: ft.AlertDialog):
        if dialog not in page.overlay:
            page.overlay.append(dialog)
        dialog.open = True
        page.update()

    def close_app_dialog(dialog: ft.AlertDialog):
        dialog.open = False
        page.update()
        if dialog in page.overlay:
            page.overlay.remove(dialog)
            page.update()

    def format_time(value: str) -> str:
        if not value:
            return "未刷新"
        try:
            return datetime.fromisoformat(value).strftime("%m-%d %H:%M")
        except Exception:
            return value[:16]

    def create_status_chip(status: str, error: str = ""):
        status_config = {
            "idle": ("待刷新", ft.Colors.BLUE_GREY),
            "refreshing": ("刷新中", ft.Colors.BLUE),
            "success": ("成功", ft.Colors.GREEN),
            "empty": ("无商品", ft.Colors.ORANGE),
            "failed": ("失败", ft.Colors.RED),
        }
        label, color = status_config.get(status or "idle", (status or "待刷新", ft.Colors.BLUE_GREY))
        return ft.Container(
            content=ft.Text(label, size=10, color=color, tooltip=error if status == "failed" else None),
            bgcolor=ft.Colors.with_opacity(0.12, color),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        )

    def refresh_source_filter_options():
        source_ref = filter_refs.get("source")
        if not source_ref or not source_ref.current:
            return
        current = source_ref.current.value or "全部来源"
        options = [ft.dropdown.Option("全部来源")]
        for source in db.get_source_options():
            label = source["label"]
            if source["count"]:
                label = f"{label} ({source['count']})"
            options.append(ft.dropdown.Option(source["url"], text=label))
        source_ref.current.options = options
        valid_values = {"全部来源", *db.get_urls()}
        if current not in valid_values:
            source_ref.current.value = "全部来源"

    def render_url_list():
        status_map = {
            "全部": "",
            "成功": "success",
            "无商品": "empty",
            "失败": "failed",
            "刷新中": "refreshing",
            "待刷新": "idle",
        }
        status_filter = status_map.get(url_status_filter["value"], "")
        all_url_items = db.get_url_items()
        url_items = [
            item for item in all_url_items
            if not status_filter or item.get("refreshStatus", "idle") == status_filter
        ]
        url_list_container.current.controls.clear()

        if not url_items:
            url_list_container.current.controls.append(
                ft.Text("暂无匹配来源", color=ft.Colors.GREY, size=13, italic=True)
            )
            url_list_container.current.update()
            return

        for item_data in url_items:
            url = item_data["url"]
            display_name = db.get_url_display(url)
            product_count = db.count_products_for_url(url)
            refresh_status = item_data.get("refreshStatus", "idle")
            last_refresh = format_time(item_data.get("lastRefreshTime", ""))
            last_error = item_data.get("lastError", "")

            def make_actions(u):
                def refresh_clicked(e):
                    refresh_single_url(u)

                def delete_clicked(e):
                    db.remove_url(u)
                    nonlocal products
                    products = db.get_products()
                    render_url_list()
                    render_products()
                    update_stats()
                    show_snackbar(f"🗑️ 已删除: {u[:30]}...")

                def rename_clicked(e):
                    name_field = ft.TextField(
                        label="自定义名称",
                        value=db.get_url_display(u) if db.get_url_display(u) != u else "",
                        autofocus=True,
                        hint_text="留空则显示原网址"
                    )

                    def save_name(e):
                        db.set_url_name(u, name_field.value)
                        close_app_dialog(dialog)
                        render_url_list()
                        render_products()
                        show_snackbar("✅ 名称已保存", ft.Colors.GREEN)

                    def close_dialog():
                        close_app_dialog(dialog)

                    dialog = ft.AlertDialog(
                        title=ft.Text("编辑监控名称"),
                        content=ft.Column([
                            name_field,
                            ft.Text(u, size=11, color=ft.Colors.ON_SURFACE, selectable=True)
                        ], tight=True, spacing=10),
                        actions=[
                            ft.TextButton("取消", on_click=lambda e: close_dialog()),
                            ft.TextButton("保存", on_click=save_name)
                        ],
                        actions_alignment=ft.MainAxisAlignment.END
                    )
                    open_app_dialog(dialog)

                return [
                    ft.IconButton(Icons.EDIT_ROUNDED, icon_size=16, width=28, height=28, tooltip="编辑名称", on_click=rename_clicked),
                    ft.IconButton(Icons.REFRESH_ROUNDED, icon_size=16, width=28, height=28, tooltip="刷新", on_click=refresh_clicked),
                    ft.IconButton(Icons.DELETE, icon_size=16, width=28, height=28, icon_color=ft.Colors.RED, tooltip="删除", on_click=delete_clicked)
                ]

            item = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                border_radius=8,
                bgcolor=ft.Colors.SURFACE_CONTAINER_LOWEST,
                content=ft.Column([
                    ft.Row([
                        ft.Text(display_name, size=13, weight=ft.FontWeight.BOLD, selectable=True, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                        create_status_chip(refresh_status, last_error),
                    ], spacing=6),
                    ft.Text(url, size=11, selectable=True, color=ft.Colors.ON_SURFACE, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Row([
                        ft.Text(f"商品 {product_count}", size=10, color=ft.Colors.ON_SURFACE),
                        ft.Text(f"更新 {last_refresh}", size=10, color=ft.Colors.ON_SURFACE, expand=True),
                        ft.IconButton(Icons.OPEN_IN_NEW, icon_size=16, width=28, height=28, tooltip="打开网页", on_click=lambda e, u=url: open_external_url(u)),
                        *make_actions(url),
                    ], spacing=2, alignment=ft.MainAxisAlignment.END),
                ], spacing=4),
            )
            url_list_container.current.controls.append(item)

        url_list_container.current.update()

    def create_url_panel():
        def change_url_status_filter(e):
            url_status_filter["value"] = e.control.value or "全部"
            render_url_list()

        return ft.Container(
            width=360,
            height=content_height,
            padding=ft.Padding.all(12),
            content=ft.Column([
                ft.Row([
                    ft.Icon(Icons.LINK, size=18, color=PRIMARY_COLOR),
                    ft.Text("监控来源", size=16, weight=ft.FontWeight.BOLD),
                    ft.Container(expand=True),
                    ft.IconButton(Icons.UPLOAD_FILE, icon_size=18, tooltip="批量导入", on_click=lambda e: import_urls_dialog()),
                    ft.IconButton(Icons.DOWNLOAD, icon_size=18, tooltip="导出网址", on_click=lambda e: export_urls()),
                    ft.IconButton(Icons.REFRESH_ROUNDED, icon_size=18, tooltip="刷新全部", on_click=lambda e: refresh_all_urls()),
                    ft.IconButton(Icons.CLEAR_ALL, icon_size=18, tooltip="清空全部", icon_color=ft.Colors.RED, on_click=lambda e: clear_all_urls())
                ], spacing=6),
                ft.Dropdown(
                    label="刷新状态",
                    value=url_status_filter["value"],
                    options=[
                        ft.dropdown.Option("全部"),
                        ft.dropdown.Option("成功"),
                        ft.dropdown.Option("无商品"),
                        ft.dropdown.Option("失败"),
                        ft.dropdown.Option("刷新中"),
                        ft.dropdown.Option("待刷新"),
                    ],
                    height=44,
                    dense=True,
                    border_radius=8,
                    text_size=12,
                    content_padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                    on_select=change_url_status_filter,
                ),
                ft.Container(
                    expand=True,
                    padding=ft.Padding.only(top=6, bottom=6),
                    content=ft.Column(ref=url_list_container, scroll=ft.ScrollMode.AUTO, spacing=2)
                ),
                create_statusbar()
            ], spacing=8),
            bgcolor=ft.Colors.SURFACE,
            border_radius=10
        )
    
    # 统计卡片
    stats_refs = {
        "total": ft.Ref[ft.Text](),
        "in_stock": ft.Ref[ft.Text](),
        "out_stock": ft.Ref[ft.Text](),
        "avg_price": ft.Ref[ft.Text]()
    }
    
    def create_stats():
        def stat_card(label: str, ref: ft.Ref[ft.Text], color: str = PRIMARY_COLOR):
            return ft.Container(
                expand=True,
                height=68,
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                bgcolor=ft.Colors.SURFACE_CONTAINER_LOWEST,
                border_radius=8,
                content=ft.Column([
                    ft.Text(label, size=12, color=ft.Colors.ON_SURFACE),
                    ft.Text("0", ref=ref, size=18, weight=ft.FontWeight.BOLD, color=color)
                ], spacing=4, alignment=ft.MainAxisAlignment.CENTER),
                alignment=ft.Alignment.CENTER
            )
        
        return ft.Row([
            stat_card("📦 商品总数", stats_refs["total"]),
            stat_card("✅ 库存充足", stats_refs["in_stock"], ft.Colors.GREEN),
            stat_card("❌ 已缺货", stats_refs["out_stock"], ft.Colors.RED),
            stat_card("💰 平均价格", stats_refs["avg_price"], ft.Colors.ORANGE)
        ], spacing=10)
    
    # 筛选栏
    filter_refs = {
        "status": ft.Ref[ft.Dropdown](),
        "source": ft.Ref[ft.Dropdown](),
        "source_status": ft.Ref[ft.Dropdown](),
        "updated": ft.Ref[ft.Dropdown](),
        "min_price": ft.Ref[ft.TextField](),
        "max_price": ft.Ref[ft.TextField](),
        "keyword": ft.Ref[ft.TextField](),
        "price_sort": ft.Ref[ft.Dropdown](),
    }
    
    def create_filters():
        def on_filter_change(e):
            product_page["value"] = 1
            render_products()

        filter_height = 56

        def filter_dropdown(ref, label: str, options: List[str], value: str, width: int = None, expand: bool = False):
            return ft.Dropdown(
                ref=ref,
                hint_text=label,
                options=[ft.dropdown.Option(option) for option in options],
                value=value,
                width=width,
                expand=expand,
                height=filter_height,
                dense=False,
                border_radius=8,
                text_size=12,
                content_padding=ft.Padding.symmetric(horizontal=12, vertical=12),
                on_select=on_filter_change,
            )

        def filter_text(ref, label: str, hint: str, width: int = None, expand: bool = False):
            return ft.TextField(
                ref=ref,
                hint_text=label,
                width=width,
                expand=expand,
                height=filter_height,
                dense=False,
                border_radius=8,
                text_size=12,
                content_padding=ft.Padding.symmetric(horizontal=12, vertical=12),
                on_change=on_filter_change,
            )
        
        first_row = ft.Row([
            filter_dropdown(filter_refs["status"], "库存状态", ["全部", "库存充足", "库存紧张", "已缺货"], "全部", width=132),
            filter_dropdown(filter_refs["source"], "商品来源", ["全部来源"], "全部来源", expand=True),
            filter_dropdown(filter_refs["source_status"], "来源状态", ["全部来源状态", "正常来源", "异常来源"], "全部来源状态", width=148),
            filter_dropdown(filter_refs["updated"], "更新时间", ["全部时间", "24小时内", "7天内"], "全部时间", width=132),
        ], alignment=ft.MainAxisAlignment.START, spacing=10)

        second_row = ft.Row([
            filter_text(filter_refs["min_price"], "最低价", "min", width=98),
            filter_text(filter_refs["max_price"], "最高价", "max", width=98),
            filter_dropdown(filter_refs["price_sort"], "价格排序", ["默认", "价格从低到高", "价格从高到低"], "默认", width=160),
            filter_text(filter_refs["keyword"], "搜索商品", "名称或来源", expand=True),
            ft.Button(
                "重置",
                icon=Icons.REFRESH_ROUNDED,
                on_click=lambda e: reset_filters(),
                height=filter_height
            )
        ], alignment=ft.MainAxisAlignment.START, spacing=10)

        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            bgcolor=ft.Colors.SURFACE_CONTAINER_LOWEST,
            border_radius=8,
            content=ft.Column([first_row, second_row], spacing=10),
        )
    
    def reset_filters():
        filter_refs["status"].current.value = "全部"
        filter_refs["source"].current.value = "全部来源"
        filter_refs["source_status"].current.value = "全部来源状态"
        filter_refs["updated"].current.value = "全部时间"
        filter_refs["min_price"].current.value = ""
        filter_refs["max_price"].current.value = ""
        filter_refs["keyword"].current.value = ""
        filter_refs["price_sort"].current.value = "默认"
        product_page["value"] = 1
        page.update()
        render_products()
    
    # 商品表格
    product_data_table = ft.Ref[ft.DataTable]()
    product_page_info = ft.Ref[ft.Text]()
    product_prev_btn = ft.Ref[ft.IconButton]()
    product_next_btn = ft.Ref[ft.IconButton]()
    product_filtered_info = ft.Ref[ft.Text]()
    table_columns = {
        "name": 420,
        "price": 90,
        "status": 110,
        "source": 230,
        "time": 90,
        "actions": 110,
    }
    
    def create_product_table():
        def on_sort(col_name: str):
            if sort_key.current == col_name:
                sort_asc["value"] = not sort_asc["value"]
            else:
                sort_key.current = col_name
                sort_asc["value"] = True
            render_products()
        
        def create_sortable_header(text: str, col_name: str, width: int):
            icon = Icons.ARROW_UPWARD_ROUNDED if (sort_key.current == col_name and sort_asc["value"]) else Icons.ARROW_DOWNWARD_ROUNDED if sort_key.current == col_name else Icons.SORT_ROUNDED
            return ft.DataColumn(
                ft.Container(
                    width=width,
                    content=ft.Row([ft.Text(text, size=12, weight=ft.FontWeight.BOLD), ft.Icon(icon, size=14)], spacing=4),
                ),
                on_sort=lambda e: on_sort(col_name)
            )
        
        return ft.Container(
            expand=True,
            content=ft.Column([
                ft.Container(
                    expand=True,
                    bgcolor=ft.Colors.SURFACE,
                    border_radius=8,
                    clip_behavior=ft.ClipBehavior.HARD_EDGE,
                    content=ft.Column([
                    ft.DataTable(
                        ref=product_data_table,
                        expand=True,
                        columns=[
                            create_sortable_header("商品名称", "name", table_columns["name"]),
                            create_sortable_header("价格", "price", table_columns["price"]),
                            create_sortable_header("库存状态", "status", table_columns["status"]),
                            create_sortable_header("来源网址", "source", table_columns["source"]),
                            create_sortable_header("更新时间", "updateTime", table_columns["time"]),
                            ft.DataColumn(ft.Container(width=table_columns["actions"], content=ft.Text("操作", size=12, weight=ft.FontWeight.BOLD)))
                        ],
                        heading_row_color=ft.Colors.SURFACE_CONTAINER_LOWEST,
                        heading_row_height=40,
                        data_row_min_height=52,
                        data_row_max_height=64,
                        horizontal_margin=18,
                        column_spacing=18
                    )
                    ], scroll=ft.ScrollMode.AUTO),
                ),
                ft.Row([
                    ft.Text("共 0 条", ref=product_filtered_info, size=11, color=ft.Colors.ON_SURFACE),
                    ft.Container(expand=True),
                    ft.IconButton(Icons.CHEVRON_LEFT, ref=product_prev_btn, icon_size=18, tooltip="上一页", on_click=lambda e: change_product_page(-1)),
                    ft.Text("第 1 / 1 页", ref=product_page_info, size=11, color=ft.Colors.ON_SURFACE),
                    ft.IconButton(Icons.CHEVRON_RIGHT, ref=product_next_btn, icon_size=18, tooltip="下一页", on_click=lambda e: change_product_page(1)),
                ], spacing=4, alignment=ft.MainAxisAlignment.END)
            ], spacing=4)
        )

    def create_product_panel():
        return ft.Container(
            expand=True,
            height=content_height,
            padding=ft.Padding.all(12),
            bgcolor=ft.Colors.SURFACE,
            border_radius=10,
            content=ft.Column([
                ft.Row([
                    ft.Icon(Icons.INVENTORY_2, size=18, color=PRIMARY_COLOR),
                    ft.Text("商品列表", size=16, weight=ft.FontWeight.BOLD),
                    ft.Container(expand=True),
                    ft.Text(f"每页 {PRODUCT_PAGE_SIZE} 条", size=11, color=ft.Colors.ON_SURFACE),
                ], spacing=8),
                create_stats(),
                create_filters(),
                create_product_table(),
            ], spacing=10)
        )
    
    # 状态栏
    status_text = ft.Ref[ft.Text]()
    
    def create_statusbar():
        return ft.Container(
            content=ft.Text("✅ 就绪 | 数据自动保存", ref=status_text, size=11, color=ft.Colors.ON_SURFACE),
            padding=ft.Padding.symmetric(vertical=8, horizontal=15),
            bgcolor=ft.Colors.SURFACE_CONTAINER_LOWEST,
            border_radius=8
        )
    
    # Snackbar 提示
    def show_snackbar(message: str, color: str = None):
        if status_text.current:
            status_text.current.value = message
            status_text.current.color = color or ft.Colors.ON_SURFACE

        snack_bar = ft.SnackBar(
            content=ft.Text(message, color=ft.Colors.WHITE if color else None),
            bgcolor=color or ft.Colors.SURFACE,
            behavior=ft.SnackBarBehavior.FLOATING,
            show_close_icon=True
        )
        try:
            page.open(snack_bar)
        except Exception:
            if snack_bar not in page.overlay:
                page.overlay.append(snack_bar)
            snack_bar.open = True
            page.update()
    
    # ==================== 业务逻辑 ====================
    
    def update_stats():
        total = len(products)
        in_stock = sum(1 for p in products if p["status"] == "in-stock")
        out_stock = sum(1 for p in products if p["status"] == "out-stock")
        avg_price = sum(p["price"] for p in products) / total if total > 0 else 0
        
        stats_refs["total"].current.value = str(total)
        stats_refs["in_stock"].current.value = str(in_stock)
        stats_refs["out_stock"].current.value = str(out_stock)
        stats_refs["avg_price"].current.value = f"¥{avg_price:.2f}"
        if header_refs["sources"].current:
            header_refs["sources"].current.value = f"{len(db.get_urls())} 个来源"
        if header_refs["products"].current:
            header_refs["products"].current.value = f"{total} 个商品"
        page.update()

    def change_product_page(delta: int):
        product_page["value"] = max(1, product_page["value"] + delta)
        render_products()
    
    def render_products():
        refresh_source_filter_options()
        # 获取筛选条件
        status_map = {"全部": "", "库存充足": "in-stock", "库存紧张": "low", "已缺货": "out-stock"}
        status_filter = status_map.get(filter_refs["status"].current.value, "")
        source_filter = filter_refs["source"].current.value if filter_refs["source"].current else "全部来源"
        source_status_filter = filter_refs["source_status"].current.value if filter_refs["source_status"].current else "全部来源状态"
        updated_filter = filter_refs["updated"].current.value if filter_refs["updated"].current else "全部时间"
        
        try:
            min_p = float(filter_refs["min_price"].current.value) if filter_refs["min_price"].current.value else 0
            max_p = float(filter_refs["max_price"].current.value) if filter_refs["max_price"].current.value else float('inf')
        except:
            min_p, max_p = 0, float('inf')
        
        keyword = filter_refs["keyword"].current.value.lower() if filter_refs["keyword"].current.value else ""
        now = datetime.now()
        
        # 筛选数据
        filtered = []
        for p in products:
            if status_filter and p["status"] != status_filter:
                continue
            if source_filter and source_filter != "全部来源" and p.get("source") != source_filter:
                continue
            source_status = db.get_url_status(p.get("source", ""))
            if source_status_filter == "正常来源" and source_status != "success":
                continue
            if source_status_filter == "异常来源" and source_status not in {"failed", "empty"}:
                continue
            if updated_filter != "全部时间":
                try:
                    updated_at = datetime.fromisoformat(p.get("updateTime", ""))
                    max_age_hours = 24 if updated_filter == "24小时内" else 24 * 7
                    if (now - updated_at).total_seconds() > max_age_hours * 3600:
                        continue
                except Exception:
                    continue
            if not (min_p <= p["price"] <= max_p):
                continue
            source_name = db.get_url_display(p.get("source", "")).lower()
            if keyword and keyword not in p["name"].lower() and keyword not in source_name:
                continue
            filtered.append(p)
        
        # 排序
        price_sort = filter_refs["price_sort"].current.value if filter_refs["price_sort"].current else "默认"
        if price_sort == "价格从低到高":
            filtered.sort(key=lambda x: x.get("price", 0))
        elif price_sort == "价格从高到低":
            filtered.sort(key=lambda x: x.get("price", 0), reverse=True)
        elif sort_key.current:
            if sort_key.current == "source":
                filtered.sort(key=lambda x: db.get_url_display(x.get("source", "")), reverse=not sort_asc["value"])
            else:
                filtered.sort(key=lambda x: x.get(sort_key.current, ""), reverse=not sort_asc["value"])
        
        # 构建表格行
        status_config = {
            "in-stock": ("✅ 充足", ft.Colors.GREEN),
            "low": ("⚠️ 紧张", ft.Colors.ORANGE),
            "out-stock": ("❌ 缺货", ft.Colors.RED)
        }

        total_filtered = len(filtered)
        total_pages = max(1, (total_filtered + PRODUCT_PAGE_SIZE - 1) // PRODUCT_PAGE_SIZE)
        product_page["value"] = min(max(1, product_page["value"]), total_pages)
        start_index = (product_page["value"] - 1) * PRODUCT_PAGE_SIZE
        page_items = filtered[start_index:start_index + PRODUCT_PAGE_SIZE]
        if product_page_info.current:
            product_page_info.current.value = f"第 {product_page['value']} / {total_pages} 页"
        if product_filtered_info.current:
            end_index = min(start_index + len(page_items), total_filtered)
            product_filtered_info.current.value = f"共 {total_filtered} 条，显示 {start_index + 1 if page_items else 0}-{end_index}"
        if product_prev_btn.current:
            product_prev_btn.current.disabled = product_page["value"] <= 1
        if product_next_btn.current:
            product_next_btn.current.disabled = product_page["value"] >= total_pages
        
        rows = []
        for p in page_items:
            display_time = datetime.fromisoformat(p["updateTime"]).strftime("%m-%d %H:%M")
            status_text, status_color = status_config.get(p["status"], (p["status"], ft.Colors.GREY))
            source_url = p["source"]
            source_display = db.get_url_display(source_url)
            short_source = source_display[:24] + "..." if len(source_display) > 24 else source_display
            
            rows.append(ft.DataRow(cells=[
                ft.DataCell(ft.Text(p["name"], size=12, weight=ft.FontWeight.W_500, width=table_columns["name"], max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)),
                ft.DataCell(ft.Text(f"¥{p['price']:.2f}", width=table_columns["price"], size=12, color=ft.Colors.RED, weight=ft.FontWeight.BOLD)),
                ft.DataCell(ft.Container(
                    content=ft.Text(status_text, size=11),
                    bgcolor=ft.Colors.with_opacity(0.15, status_color),
                    border_radius=20,
                    width=table_columns["status"] - 8,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                    alignment=ft.Alignment.CENTER_LEFT,
                )),
                ft.DataCell(ft.Row([
                    ft.Text(
                        short_source,
                        size=11,
                        color=PRIMARY_COLOR,
                        width=table_columns["source"] - 36,
                        overflow=ft.TextOverflow.ELLIPSIS,
                        tooltip=source_url,
                        on_tap=lambda e, u=source_url: open_external_url(u)
                    ),
                    ft.IconButton(
                        Icons.OPEN_IN_NEW,
                        icon_size=15,
                        tooltip="打开来源网址",
                        on_click=lambda e, u=source_url: open_external_url(u)
                    )
                ], spacing=0, tight=True)),
                ft.DataCell(ft.Text(display_time, width=table_columns["time"], size=11, color=ft.Colors.ON_SURFACE)),
                ft.DataCell(ft.Row([
                    ft.IconButton(Icons.REFRESH_ROUNDED, width=34, height=34, icon_size=16, tooltip="刷新", on_click=lambda e, u=source_url: refresh_single_url(u)),
                    ft.IconButton(Icons.EDIT_ROUNDED, width=34, height=34, icon_size=16, tooltip="编辑", on_click=lambda e, pid=p["id"]: edit_product(pid)),
                    ft.IconButton(Icons.DELETE_ROUNDED, width=34, height=34, icon_size=16, icon_color=ft.Colors.RED, tooltip="删除", on_click=lambda e, pid=p["id"]: delete_product(pid))
                ], width=table_columns["actions"], spacing=2))
            ]))
        
        if not rows:
            rows = [ft.DataRow(cells=[
                ft.DataCell(ft.Text("📭 暂无匹配商品", size=13, color=ft.Colors.GREY, italic=True)),
                ft.DataCell(ft.Text("")),
                ft.DataCell(ft.Text("")),
                ft.DataCell(ft.Text("")),
                ft.DataCell(ft.Text("")),
                ft.DataCell(ft.Text("")),
            ])]
        
        product_data_table.current.rows = rows
        page.update()
    
    async def scrape_and_store_url(url: str) -> tuple[bool, str]:
        nonlocal products
        db.update_url_status(url, "refreshing")
        render_url_list()
        try:
            new_products = await ProductScraper.scrape(url)
            db.replace_products_for_url(url, new_products)
            db.update_url_status(url, "empty" if not new_products else "success")
            products = db.get_products()
            render_url_list()
            render_products()
            update_stats()
            return True, ""
        except Exception as ex:
            message = str(ex)
            log_scrape_failure(url, db.get_url_display(url), message)
            db.update_url_status(url, "failed", message)
            products = db.get_products()
            render_url_list()
            render_products()
            update_stats()
            return False, message

    def refresh_single_url(url: str):
        show_snackbar(f"🔄 刷新中: {db.get_url_display(url)[:40]}...")
        async def refresh_task():
            ok, message = await scrape_and_store_url(url)
            if ok:
                show_snackbar("✅ 刷新完成", ft.Colors.GREEN)
            else:
                show_snackbar(f"❌ 刷新失败: {message}", ft.Colors.RED)
        page.run_task(refresh_task)
    
    def refresh_all_urls():
        urls = db.get_urls()
        if not urls:
            show_snackbar("⚠️ 暂无监控网址", ft.Colors.ORANGE)
            return
        
        show_snackbar(f"🔄 正在并发刷新 {len(urls)} 个网址...")
        
        async def batch_refresh():
            semaphore = asyncio.Semaphore(min(8, max(4, len(urls))))

            async def run_one(url: str):
                async with semaphore:
                    return await scrape_and_store_url(url)

            results = await asyncio.gather(*(run_one(url) for url in urls))
            success_count = sum(1 for ok, _ in results if ok)
            failed_count = len(results) - success_count
            color = ft.Colors.GREEN if failed_count == 0 else ft.Colors.ORANGE
            show_snackbar(f"✅ 刷新完成: 成功 {success_count}，失败 {failed_count}", color)
        
        page.run_task(batch_refresh)

    def export_urls():
        export_path = os.path.abspath(URL_EXPORT_FILE)
        with open(export_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write(db.export_url_csv_text())
        show_snackbar(f"✅ 已导出网址: {export_path}", ft.Colors.GREEN)

    def import_urls_dialog():
        import_field = ft.TextField(
            label="批量导入网址",
            hint_text="每行一个网址，或使用：名称,网址",
            multiline=True,
            min_lines=10,
            max_lines=14,
            width=560,
        )

        def do_import(e):
            added = db.import_urls_from_text(import_field.value or "")
            close_app_dialog(dialog)
            render_url_list()
            render_products()
            update_stats()
            color = ft.Colors.GREEN if added else ft.Colors.ORANGE
            show_snackbar(f"✅ 导入完成，新增 {added} 个网址", color)

        def close_dialog():
            close_app_dialog(dialog)

        dialog = ft.AlertDialog(
            title=ft.Text("批量导入监控网址"),
            content=ft.Column([
                import_field,
                ft.Text("支持格式：网址；名称,网址；名称<Tab>网址。重复网址会自动跳过。", size=11, color=ft.Colors.ON_SURFACE)
            ], tight=True, spacing=10),
            actions=[
                ft.TextButton("取消", on_click=lambda e: close_dialog()),
                ft.TextButton("导入", on_click=do_import),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        open_app_dialog(dialog)
    
    def clear_all_urls():
        def confirm_clear(e):
            close_app_dialog(dialog)
            db.clear_all()
            nonlocal products
            products = []
            render_url_list()
            render_products()
            update_stats()
            show_snackbar("🗑️ 已清空全部数据")
        
        dialog = ft.AlertDialog(
            title=ft.Text("⚠️ 确认清空"),
            content=ft.Text("确定要清空所有监控网址和商品数据？\n此操作不可恢复！"),
            actions=[
                ft.TextButton("取消", on_click=lambda e: close_dialog()),
                ft.TextButton("清空", style=ft.ButtonStyle(bgcolor=ft.Colors.RED, color=ft.Colors.WHITE), on_click=confirm_clear)
            ],
            actions_alignment=ft.MainAxisAlignment.END
        )
        def close_dialog():
            close_app_dialog(dialog)
        open_app_dialog(dialog)
    
    def edit_product(product_id: str):
        show_snackbar("✏️ 编辑功能需后端支持", ft.Colors.BLUE)
    
    def delete_product(product_id: str):
        def confirm_delete(e):
            close_app_dialog(dialog)
            # 简化：实际应从数据库删除
            nonlocal products
            products = [p for p in products if p["id"] != product_id]
            db.data["products"] = products
            db.save()
            render_url_list()
            render_products()
            update_stats()
            show_snackbar("🗑️ 已删除商品")
        
        dialog = ft.AlertDialog(
            title=ft.Text("确认删除"),
            content=ft.Text("确定要删除此商品？"),
            actions=[
                ft.TextButton("取消", on_click=lambda e: close_dialog()),
                ft.TextButton("删除", style=ft.ButtonStyle(bgcolor=ft.Colors.RED, color=ft.Colors.WHITE), on_click=confirm_delete)
            ],
            actions_alignment=ft.MainAxisAlignment.END
        )
        def close_dialog():
            close_app_dialog(dialog)
        open_app_dialog(dialog)
    
    # ==================== 初始化 ====================
    
    def on_window_event(e):
        """窗口事件处理"""
        if e.data == "close":
            db.save()
            page.window_destroy()
    
    # 构建界面
    page.on_window_event = on_window_event
    
    page.add(
        # 顶部工具栏
        create_toolbar(),
        ft.Container(height=10),
        
        # 主体内容（左右分栏）
        ft.Row([
            # 左侧网址面板
            create_url_panel(),
            
            # 右侧商品面板
            create_product_panel()
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
    )
    
    # 初始渲染
    render_url_list()
    render_products()
    update_stats()


# ==================== 程序入口 ====================
