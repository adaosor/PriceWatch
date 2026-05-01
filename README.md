# 商品监控管理台

一个基于 Flet 的桌面商品监控工具，用于维护监控来源网址、抓取商品列表、筛选商品状态，并记录抓取失败日志。

## 启动 Web 前端

现在推荐使用 `index.html` 作为前端，通过本地 Python API 提供数据和抓取能力：

在项目目录运行：

```powershell
cd D:\data\opencode\webtest
python .\server.py
```

然后在浏览器打开：

```text
http://127.0.0.1:8000
```

如果系统默认 `python` 不是项目使用的环境，可以指定 Python 路径：

```powershell
D:\aaarj\python\python.exe .\server.py
```

`felt.py` 仍保留为旧版 Flet 桌面入口，但当前建议使用 `server.py + index.html`。

## 打包成本地 Web 服务 EXE

项目已提供打包脚本：

```powershell
cd D:\data\opencode\webtest
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

打包完成后会生成：

```text
dist\ProductMonitorServer.exe
```

运行 `ProductMonitorServer.exe` 后，在浏览器打开：

```text
http://127.0.0.1:8000
```

首次运行时，如果 exe 同目录没有 `monitor_data.json`，程序会从打包内置数据复制一份；之后的数据和日志会保存在 exe 同目录，方便备份和迁移。

## 打包成桌面窗口 EXE

如果希望双击后直接打开应用窗口，而不是手动打开浏览器，可以运行：

```powershell
cd D:\data\opencode\webtest
powershell -ExecutionPolicy Bypass -File .\build_desktop_exe.ps1
```

打包完成后会生成：

```text
dist\ProductMonitorDesktop.exe
```

桌面窗口版会自动启动本地 API 服务，并在窗口中打开前端页面；关闭窗口后服务会一起退出。

## 主要功能

- 添加、删除、编辑监控来源网址
- 为监控来源设置自定义名称
- 单个刷新或批量刷新监控来源
- 按刷新状态筛选监控来源：全部、成功、失败、刷新中
- 展示商品名称、价格、库存状态、来源网址、更新时间
- 商品列表支持来源、库存状态、来源状态、更新时间、价格区间、关键词筛选
- 商品列表分页显示
- 可直接打开监控来源网址和商品来源网址
- 批量导入、导出监控来源
- 抓取失败原因写入日志，并自动清理旧日志

## 文件结构

```text
webtest/
├─ felt.py              # 旧版 Flet 桌面入口
├─ server.py            # index.html 本地后端服务和 API
├─ index.html           # Web 前端页面
├─ ui.py                # Flet 界面和交互逻辑
├─ data_manager.py      # 数据读写、导入导出、来源状态管理
├─ scraper.py           # 商品抓取和页面解析逻辑
├─ models.py            # 公共配置常量
├─ monitor_data.json    # 本地持久化数据
├─ logs/                # 抓取失败日志目录
└─ README.md
```

## 数据文件

应用数据保存在：

```text
monitor_data.json
```

其中包含：

- `urls`：监控来源列表、名称、刷新状态、最后刷新时间、失败原因
- `products`：抓取到的商品列表

## 日志

抓取失败会写入：

```text
logs/scraper-YYYY-MM-DD.log
```

日志内容包含：

- 失败时间
- 监控来源名称
- 来源 URL
- 失败原因

旧日志会自动清理，默认保留天数在 [models.py](D:/data/opencode/webtest/models.py) 中配置：

```python
LOG_RETENTION_DAYS = 14
```

## 批量导入格式

点击左侧“批量导入”按钮后，可粘贴以下格式：

```text
https://example.com/shop
店铺名称,https://example.com/shop
店铺名称	https://example.com/shop
```

重复网址会自动跳过。

## 导出

点击左侧“导出网址”按钮，会生成：

```text
monitor_urls_export.csv
```

导出内容包含名称、网址、商品数、刷新状态、最后刷新时间和失败原因。

## 常见问题

### 启动后窗口显示不完整

当前窗口尺寸在 [ui.py](D:/data/opencode/webtest/ui.py) 中配置：

```python
page.window.width = 1600
page.window.height = 940
page.window.min_width = 1280
page.window.min_height = 860
```

如果屏幕分辨率较小，可以适当降低这些值。

### 商品抓取失败

可能原因包括：

- 网站需要登录
- 网站接口变更
- 网络请求失败
- 页面为动态加载且无法从静态内容识别商品
- 网站风控拦截

失败详情可查看 `logs/` 目录下当天的日志文件。

### 商品列表为空

可以检查：

- 是否有监控来源
- 监控来源是否刷新成功
- 商品筛选条件是否过窄
- `monitor_data.json` 是否存在有效商品数据

## 验证代码

修改代码后可以运行：

```powershell
python -m py_compile .\server.py .\felt.py .\models.py .\data_manager.py .\scraper.py .\ui.py
```

如果没有输出，说明语法检查通过。
