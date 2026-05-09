# PriceWatch

这是一个 Windows 桌面版商品监控工具。当前仓库保留的主运行链路是 `PriceWatch.exe`，它会启动本地 HTTP 服务并加载前端界面，用于管理监控来源、抓取商品、筛选商品列表、导入导出来源和查看错误日志。
![alt text](image.png)
## 运行

直接运行打包后的程序：

```text
dist\PriceWatch.exe
```

首次启动时，如果同目录下没有 `monitor_data.json`，程序会使用打包内置数据创建一份。

## 打包

在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop_exe.ps1
```

打包完成后会生成：

```text
dist\PriceWatch.exe
```

## 功能

- 添加、编辑、删除监控来源
- 来源状态筛选：全部、成功、无商品、失败
- 长按来源筛选栏按钮 1 秒，可删除该筛选下的全部来源及关联商品
- 单个刷新和批量刷新
- 按来源、库存状态、更新时间、价格区间和关键字筛选商品
- 商品列表分页显示
- 导出监控来源为 CSV 模板
- 批量导入监控来源，支持粘贴文本或选择导出的 CSV 文件
- 抓取失败记录日志，并自动清理旧日志
- 设置自动刷新间隔
- 设置关键词价格提醒：商品名称或来源名称命中关键词，价格达到预期价格，且库存状态匹配时提醒；同一关键词只提醒一次，命中多个商品时会汇总提醒

## 来源管理

- `添加来源`：新增单个监控网址，新增后会自动尝试刷新。
- `编辑`：修改来源名称或网址。
- `删除`：删除单个来源，同时删除该来源下的商品数据。
- `刷新`：刷新单个来源。
- `批量刷新`：刷新所有来源。
- `来源筛选栏`：点击 `全部`、`成功`、`无商品`、`失败` 切换来源列表。
- `批量删除当前筛选`：长按任一来源筛选按钮 1 秒，弹出确认框后可删除当前筛选下的全部来源。比如长按 `无商品` 会删除所有无商品来源，长按 `失败` 会删除所有失败来源。

## 导入与导出

### 导出

点击 `导出` 会生成 `monitor_urls_export.csv`。文件使用 UTF-8 BOM 编码，方便 Excel 直接打开，内容包含这些列：

```text
name,url,product_count,refresh_status,last_refresh_time,last_error
```

也可以通过本地接口导出：

```text
GET /api/export
POST /api/export
```

### 导入

点击 `批量导入` 后，可以粘贴文本，也可以选择导出的 CSV 文件。支持以下格式：

- 每行一个网址
- `名称,网址`
- `名称<Tab>网址`
- 直接导出的 CSV 模板文件

导入时会自动跳过重复网址，也会自动忽略 CSV 表头和无效行。

CSV 模板可以保留导出文件中的全部列，导入时会自动识别 URL 所在列和名称列。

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
  index.html               # 前端页面结构
  assets/                  # 前端样式和业务脚本
  data_manager.py          # 数据读写、导入导出、来源状态管理
  scraper.py               # 商品抓取与页面解析
  models.py                # 常量配置
  monitor_data.json        # 默认数据
  build_desktop_exe.ps1    # 打包脚本
  PriceWatch.spec
```

## 校验

修改后可以先做语法检查。建议使用 `-B`，避免检查时更新 `__pycache__`：

```powershell
python -B -m py_compile .\desktop_app.py .\server.py .\models.py .\data_manager.py .\scraper.py
```

如果修改了 `index.html` 或 `assets\app.js`，可以检查前端脚本语法：

```powershell
@'
const fs = require('fs');
new Function(fs.readFileSync('D:/data/Code/webtest/assets/app.js', 'utf8'));
console.log('frontend script ok');
'@ | node -
```

## 工程说明

- `assets/styles.css`：前端样式。
- `assets/app.js`：前端业务脚本，包含列表渲染、导入导出和后台刷新任务轮询。
- 设置数据保存在 `monitor_data.json` 的 `settings` 字段中，包含自动刷新间隔、批量刷新并发数和关键词价格提醒规则。价格提醒规则支持关键词、预期价格、库存状态和启用状态；桌面提醒使用 Windows 右下角气泡通知。
- `requirements.txt`：开发和打包依赖。
- `dist`、`__pycache__` 和日志文件是生成物，不应提交到 Git。

## 更新时间规则

- 来源刷新时间表示该监控网址最近一次刷新成功的时间。
- 商品更新时间表示商品数据被抓取并写入商品列表的时间。
- 如果一次刷新后商品名称、价格、库存状态和来源都没有变化，程序会跳过商品列表重写，因此商品更新时间不会变化。
- 如果价格、库存状态、商品名称或商品列表发生变化，该来源下的商品数据会被替换，商品更新时间会更新为本次抓取时间。
- 因此可能出现“来源刷新时间已更新，但商品更新时间未更新”的情况，这表示刷新执行成功，但商品数据内容没有变化。

## 抓取网站限制

- 只允许监控 `http://` 和 `https://` 网址。
- 会拒绝本机、内网、链路本地、保留地址和组播地址，例如 `localhost`、`127.0.0.1`、`192.168.x.x`、`10.x.x.x`。
- 适合抓取公开、无需登录、商品数据在 HTML 或公开接口中的网站。
- 当前内置支持部分店铺接口，例如 `/shopApi/Shop/categoryList`、`/shopApi/Shop/goodsList`、`/api/storefront/products`、`/user/api/index/commodity`，并会尝试从普通 HTML/JSON 片段中识别商品名、价格和库存状态。
- 如果网站完全依赖前端 JavaScript 渲染，且初始 HTML 或公开接口中没有商品数据，可能无法抓取。
- 不支持需要登录、验证码、滑块验证、复杂 Cloudflare/强反爬或加密脚本解密的站点。
- 通用解析依赖常见价格和库存文本；字段格式过于特殊、价格不是常规数字格式、商品信息嵌在加密脚本里时，可能识别失败。
- 单个网络请求有超时控制；临时网络错误和 `429/5xx` 会重试 3 次。
- 抓取会记住每个来源上次成功的抓取策略，下次优先使用该策略，减少无效探测。
- 商品列表未变化时不会重写整段商品数据，只更新来源刷新状态。
- 批量刷新使用后台任务，并发数可在设置中调整，默认 8，范围 1-32。

## 本地安全边界

- 本地 API 只接受带有当前进程令牌的请求。令牌由后端启动时生成，并注入到本地页面的 `app-token` meta 中。
- `/api/*` 请求会校验 `Host`、`Origin`/`Referer` 和 `X-App-Token`，未授权请求会返回 `401` 或 `403`。
- JSON 请求体限制为 1MB，避免异常大请求拖慢本地服务。
- 新增、编辑和批量导入来源时会拒绝本机、内网、链路本地等明显不应由商品监控抓取的地址。
