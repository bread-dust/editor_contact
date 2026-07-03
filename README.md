# Editor Contact Finder

一个用 Python 标准库构建的公开联系人发现工具。输入域名后，它会按下面顺序寻找编辑、内容、媒体、PR、投稿相关联系人：

1. 官方公开页面：`/contact`、`/about`、`/team`、`/press`、`/advertise`、`/write-for-us` 等。
2. 站内结构：先读 `robots.txt` 和 sitemap，再从官方页面继续发现作者页、团队页、新闻页、投稿页等内部链接。
3. 搜索引擎补充：默认启用，可使用 Bing Web Search API、Serper API，或公开 DuckDuckGo HTML 结果。
4. 第三方线索兜底：LinkedIn、Trustpilot、ZoomInfo、目录页、PDF 等只作为中低置信度线索。

它不会使用私密数据库，只提取公开网页、源码 `mailto:`、搜索结果摘要和公开第三方页面里的线索。

## 快速使用

```bash
python3 -m editor_contact example.com
```

导出 JSON：

```bash
python3 -m editor_contact example.com --format json --output result.json
```

扫描多个域名：

```bash
python3 -m editor_contact example.com another-site.org --format csv --output contacts.csv
```

从文件批量扫描，并发写出 CSV：

```bash
python3 -m editor_contact --input data/domains_batch.txt --workers 4 --format csv --output contacts.csv
```

限制抓取数量和超时时间：

```bash
python3 -m editor_contact example.com --max-pages 30 --timeout 15
```

启用 Playwright 浏览器兜底前，先安装可选依赖和 Chromium：

```bash
python3 -m pip install '.[browser]'
python3 -m playwright install chromium
```

浏览器兜底默认开启；如果只想使用轻量 HTTP 抓取：

```bash
python3 -m editor_contact example.com --no-browser
```

查看 pipeline 阶段日志：

```bash
python3 -m editor_contact example.com --log-level INFO
```

忽略 `robots.txt`：

```bash
python3 -m editor_contact example.com --ignore-robots
```

## 项目框架

当前框架参考了 `outreach_automationv2` 的分层方式，但保留为轻量 CLI 工具：

```text
src/editor_contact/
  core/
    config.py          # 集中配置、路径、抓取策略常量
    logging_config.py  # 控制台 + rotating file 日志
  anti_bot.py          # 请求头、阻断页判断、429 冷却
  browser.py           # 可选 Playwright 渲染兜底
  crawler.py           # robots/sitemap/官方页面抓取
  extractor.py         # 联系人、邮箱、角色线索提取
  search.py            # 搜索引擎补充
  pipeline.py          # normalize → crawl → extract → search → finalize 编排
  runner.py            # 稳定的程序调用入口
  cli.py               # 命令行入口
```

`pipeline_events` 会记录每个域名在各阶段的状态、耗时和摘要，便于后续批量跑域名时定位问题。

## 搜索补充优化

搜索补充现在不是直接相信搜索摘要，而是按候选来源处理：

1. `site:domain ...` 得到的官网 HTML URL 会进入 `official_search_result`，再回灌给 crawler 抓正文。
2. LinkedIn、ZoomInfo、Trustpilot、目录站等会作为第三方弱证据，只贡献职位/人名线索，不直接贡献邮箱。
3. PDF 会保留为 `pdf` 来源，适合从标题/摘要里辅助判断媒体包或 press kit。
4. 如果官网搜索结果已经出现强信号，比如 `editor@`、`press@`、`media contact`，会减少第三方搜索，降低噪声和成本。
5. 搜索结果会缓存到 `data/search_cache.jsonl`，重复跑同一 query 时优先读取缓存。
6. pipeline 会记录搜索 provider、query 数、cache hit/miss、官网候选、弱证据和 LinkedIn 候选数量。

关闭搜索缓存：

```bash
EDITOR_CONTACT_NO_SEARCH_CACHE=1 python3 -m editor_contact example.com
```

## 可选搜索 API

没有 API 时，工具仍会扫描官网公开页面，并尝试 DuckDuckGo HTML 搜索结果。为了更稳定的搜索结果，可设置：

```bash
export BING_SEARCH_KEY="..."
```

或：

```bash
export SERPER_API_KEY="..."
```

## 爬虫和反阻断机制

当前版本参考了 `/Users/artrix/Documents/outreach_automationv2` 的爬虫策略，并用 Python 标准库实现了适合本工具的轻量版本：

- 使用更像真实浏览器的请求头，包括 `Accept-Language`、`Sec-Fetch-*`、`DNT` 等。
- 先读取 `robots.txt`，尊重抓取许可，并解析其中的 `Sitemap:`。
- 没有 robots sitemap 时，尝试 `/sitemap.xml`、`/sitemap_index.xml`、`/page-sitemap.xml` 等常见路径。
- sitemap 只保留 Contact / About / Team / Press / Editorial / Author / Advertise / Submit 等高价值 URL，避免无意义抓取。
- 非首页请求带上 `Referer` 和 `Sec-Fetch-Site: same-origin`，模拟站内导航。
- 5xx 错误使用指数退避重试。
- 遇到 `429` 会解析 `Retry-After`，并对该域名设置冷却，不继续打同一域名。
- 识别 Cloudflare、Akamai、PerimeterX、CAPTCHA、JS challenge、403/429 等阻断页。
- 被判断为阻断页的内容不会进入邮箱和联系人提取，避免把 WAF/支持邮箱误判成编辑联系人。
- Playwright 可选兜底：HTTP 抓取遇到阻断页、JS shell、403/503、空 HTML 时，若本机已安装 Playwright，会用 headless Chromium 渲染同一 URL，并复用浏览器上下文 cookie。
- 浏览器路径会阻断图片、字体、媒体、常见广告/分析请求，降低带宽和超时概率。
- 遇到 CAPTCHA 或 WAF 仍会标记为 blocked，不会把阻断页内容当作联系人来源。

## 输出字段

- `domain`
- `editor_names`
- `people_names`
- `people_roles`
- `editorial_emails`
- `pr_submission_emails`
- `general_emails`
- `evidence_confidence`
- `contactability_score`
- `official_sources`
- `linkedin_sources`
- `third_party_sources`
- `pdf_sources`
- `people`
- `sources`
- `source_types`
- `confidence`
- `notes`
- `pipeline_events`

## 置信度逻辑

- `High`：官网 Contact/About/Team/Press/Author 页面直接确认相关姓名或邮箱。
- `Medium`：官网页面出现弱相关上下文，或搜索结果指向官方页面。
- `Low`：只来自第三方目录、LinkedIn 摘要、搜索摘要，或只有通用邮箱。

另外还会输出：

- `evidence_confidence`：证据来源本身的可信度。
- `contactability_score`：0-100 的可联系程度，编辑邮箱、PR 邮箱、通用邮箱、编辑姓名和官网证据都会加分。

## 注意

公开网页结构差异很大，本工具使用启发式规则，不保证 100% 准确。建议把输出当作 outreach research 初稿，再人工核对关键联系人。
