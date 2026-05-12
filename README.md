# PriceWatch

PriceWatch 是一个 Windows 桌面商品监控工具。桌面程序会启动本地 HTTP 服务并加载前端页面，用于管理监控来源、抓取商品、筛选商品列表、批量导入导出来源，以及查看抓取日志。

## 运行

直接运行打包后的程序：

```text
dist\PriceWatch.exe
```

开发环境也可以直接启动桌面壳：

```powershell
python .\desktop_app.py
```

首次启动时，如果同目录下没有 `monitor_data.json`，程序会自动创建默认数据文件。

## 打包

在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_desktop_exe.ps1
```

打包完成后会生成：

```text
dist\PriceWatch.exe
```

## 主要功能

- 添加、编辑、删除监控来源
- 来源状态筛选：全部、成功、无商品、失败
- 长按来源筛选按钮 1 秒，可批量删除该筛选下的全部来源
- 单个刷新和批量刷新
- 商品列表支持按来源、库存、更新时间、价格区间、关键词筛选
- 商品列表支持标价 / 单价切换
- 商品列表支持价格排序
- 商品列表分页显示
- 批量导入监控来源
- 导出监控来源 CSV
- 抓取失败日志记录与自动清理
- 自动刷新设置
- 关键词价格提醒
- 可记住商品列表筛选状态

## 商品列表筛选记住规则

在“设置”中开启“记住筛选”后，以下状态会持久化到 `monitor_data.json` 的 `settings.storedProductFilters`：

- 来源
- 库存
- 更新时间
- 最低价格
- 最高价格
- 关键词
- 标价 / 单价显示模式
- 价格排序状态

说明：

- 默认开启记住筛选。
- 关闭“记住筛选”后，会清空已保存的筛选状态。
- 记住功能现在走后端持久化，不依赖浏览器 `localStorage`，因此不会受到桌面端动态端口变化影响。
- 如果上次保存的来源已经不存在，页面恢复时会自动回退到“全部来源”。

## 来源管理

- `添加来源`：新增单个监控 URL，新增后会自动尝试刷新
- `编辑`：修改来源名称或 URL
- `删除`：删除单个来源，同时删除该来源下的商品数据
- `刷新`：刷新单个来源
- `批量刷新`：刷新全部来源
- `来源筛选栏`：点击“全部 / 成功 / 无商品 / 失败”切换来源列表
- `长按批量删除`：长按任一来源筛选按钮 1 秒，可删除当前筛选下的全部来源

## 导入与导出

### 导出

点击“导出”会生成：

```text
monitor_urls_export.csv
```

导出文件使用 UTF-8 BOM 编码，便于 Excel 直接打开，内容包含：

```text
name,url,product_count,refresh_status,last_refresh_time,last_error
```

也可以通过本地接口导出：

```text
GET /api/export
POST /api/export
```

### 导入

点击“批量导入”后，可以粘贴文本，也可以选择 CSV 文件。支持以下格式：

- 每行一个 URL
- `名称,URL`
- `名称<Tab>URL`
- 使用导出得到的 CSV 模板

导入时会自动跳过重复 URL，也会自动忽略表头和无效行。

## 设置

当前设置保存在 `monitor_data.json` 的 `settings` 字段，主要包括：

- 自动刷新间隔
- 批量刷新并发数
- 桌面提醒开关
- 记住筛选开关
- 随机化刷新间隔
- 分批轮询
- 失败后指数退避
- 命中验证后暂停来源
- 关键词价格提醒规则

关键词价格提醒规则支持以下维度：

- 关键词
- 目标价格
- 标价 / 单价模式
- 库存状态
- 启用状态

## 数据文件

程序会在当前目录读写以下文件：

```text
monitor_data.json
logs\scraper-YYYY-MM-DD.log
monitor_urls_export.csv
```

- `monitor_data.json`：来源、商品、设置
- `logs`：抓取失败日志
- `monitor_urls_export.csv`：导出文件

如果需要重置数据，可以在关闭程序后删除 `monitor_data.json` 和 `logs` 目录。

## 项目结构

```text
PriceWatch/
  desktop_app.py
  server.py
  index.html
  assets/
    app.js
    styles.css
  data_manager.py
  scraper.py
  models.py
  monitor_data.json
  build_desktop_exe.ps1
  PriceWatch.spec
```

## 校验

修改 Python 文件后建议先做语法检查：

```powershell
python -B -m py_compile .\desktop_app.py .\server.py .\models.py .\data_manager.py .\scraper.py
```

修改前端脚本后可检查语法：

```powershell
node --check .\assets\app.js
```

## 更新时间规则

- 来源刷新时间表示该来源最近一次刷新完成的时间
- 商品更新时间表示该商品数据最近一次被抓取并写入列表的时间
- 如果刷新执行成功，但商品内容没有发生变化，可能出现“来源刷新时间更新了，商品更新时间未更新”的情况

## 抓取限制

- 只允许监控 `http://` 和 `https://` URL
- 拒绝本机、内网、回环、本地链路和保留地址
- 适合抓取公开、无需登录、商品信息能从 HTML 或公开接口获取的网站
- 不支持需要登录、验证码、滑块、人机验证或复杂反爬的网站
- 批量刷新使用后台任务，并发数可在设置中调整，默认 8，范围 1-32

## 本地安全边界

- 本地 API 仅接受带当前进程令牌的请求
- `/api/*` 会校验 `Host`、`Origin` / `Referer` 和 `X-App-Token`
- JSON 请求体限制为 1MB
- 新增、编辑、导入来源时会拦截明显不应被监控的本地或内网地址
