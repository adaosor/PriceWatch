# ProductMonitorDesktop

这是一个 Windows 桌面版商品监控工具。当前仓库保留的主运行链路是 `ProductMonitorDesktop.exe`，它会启动本地 HTTP 服务并加载前端界面，用于管理监控来源、抓取商品、筛选列表、导入导出和查看日志。

## 运行

直接运行打包后的程序：

```text
dist\ProductMonitorDesktop.exe
```

首次启动时，如果同目录下没有 `monitor_data.json`，程序会使用打包内置数据创建一份。

## 打包

在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop_exe.ps1
```

打包完成后会生成：

```text
dist\ProductMonitorDesktop.exe
```

## 功能

- 添加、编辑、删除监控来源
- 单个刷新和批量刷新
- 按来源、库存状态、更新时间、价格区间和关键字筛选商品
- 商品列表分页显示
- 导出监控来源为 CSV 模板
- 批量导入监控来源，支持粘贴文本或选择导出的 CSV 文件
- 抓取失败记录日志，并自动清理旧日志

## 导入与导出

### 导出

导出按钮会生成 `monitor_urls_export.csv`，文件内容包含这些列：

```text
name,url,product_count,refresh_status,last_refresh_time,last_error
```

### 导入

批量导入支持以下格式：

- 每行一个网址
- `名称,网址`
- `名称<Tab>网址`
- 直接导出的 CSV 模板文件

导入时会自动跳过重复网址，也会自动忽略 CSV 表头和无效行。

## 数据文件

程序会把数据保存在桌面版程序同目录下：

```text
monitor_data.json
logs\scraper-YYYY-MM-DD.log
monitor_urls_export.csv
```

- `monitor_data.json`：来源、商品和状态数据
- `logs`：抓取失败日志
- `monitor_urls_export.csv`：导出文件

如果需要重置数据，可以在关闭程序后删除 `monitor_data.json` 和 `logs` 目录。

## 项目结构

```text
webtest/
  desktop_app.py           # 桌面程序入口，启动本地服务并打开窗口
  server.py                # 本地 HTTP API
  index.html               # 前端页面
  data_manager.py          # 数据读写、导入导出、来源状态管理
  scraper.py               # 商品抓取与页面解析
  models.py                # 常量配置
  monitor_data.json        # 默认数据
  build_desktop_exe.ps1    # 打包脚本
  ProductMonitorDesktop.spec
```

## 校验

修改后可以先做语法检查：

```powershell
python -m py_compile .\desktop_app.py .\server.py .\models.py .\data_manager.py .\scraper.py
```

