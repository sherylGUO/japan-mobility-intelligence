# 日本出行市场情报中心 V0.3 — 信源扩展与周期检索

**状态：实现代码与本地样例测试；尚未部署，尚未完成云端联网验收。** 不需要 Codex。此包为公开 GitHub Pages 部署版。数据是公开原文/索引/版本记录；不是自动完成复核的市场研究报告。初始 10 条由人工查原文核对（V0.2.1 的 3 条 + V0.3 的 7 条），不是采集程序成功运行的证明。

## 1. 实现范围

`152` 个配置目标（**不是152个独立网站，也不等于152个已抓通渠道**）：8 个原站列表、2 个政府归档任务、6 个 RSS、6 个日区 App Store ID lookup、3 个 GDELT 免费发现任务、123 个 Brave 定向搜索目标（包括10个运输局和47个都道府县关键词范围）、1 个 EDINET API、3 个需授权/人工渠道。详见 `sources.json`。同一原站的多个入口或不同区域任务会重复出现。

- 无 API Key：25 个公开页面、RSS、Apple API、GDELT 和归档任务可尝试运行。某些站点可能改版、拒绝机器人或停止提供 RSS，运行结果会显示失败。GDELT 最近约3个月新闻索引，非全部媒体；Data: The GDELT Project (https://www.gdeltproject.org/)。
- `BRAVE_SEARCH_API_KEY`：123 个按站点和业务词限定的搜索目标，按 JST 月份分段；搜索结果只是候选线索，不能当成已核发布日期。每查询最多20条，可能遗漏，受引擎索引、服务配额和访问条件限制。官方文档 https://api-dashboard.search.brave.com/api-reference/web/search/get 。
- `EDINET_API_KEY`：按日取披露文件索引；不是已分析财报，不抓取受限制文件。金融厅 https://www.fsa.go.jp/search/20130917.html 。JPX 明确要求勿用爬虫自动取得适时披露（https://www.jpx.co.jp/listing/disclosure/01.html）；保留人工/授权 TDnet API 路线，不绕过限制。
- 日区 App Store 版本元数据：GO 双端、Uber 双端、S.RIDE 乘客、DiDi 乘客。日本商店版本记录不能证明日本功能上线；未确认的司机 App、Google Play、帮助中心/司机手册通过定向搜索发现，登录后和灰度 UI 需授权实机验证。Apple API 文档 https://performance-partners.apple.com/search-api 。
- 自动分类、URL及同品牌精确标题/日期去重、日期缺失分离、历史保留、变更待复核、逐源运行记录；不同媒体报道同一事件的语义去重、独立复核、正式中文摘要及图证仍未自动化。
- 运营地区名单须由业务确认更新；DiDi 12月1日官方公告提及45都道府县，与旧规范33个名单不同，不自动将旧名单当作最新事实。

## 2. 云端部署（首次，最少配置）

1. 打开 https://github.com/new ，建立名为 `japan-mobility-intelligence` 的 **Public** 仓库，初始化 README。不要使用 Mewverse 仓库。先确认公司允许使用个人云；仅收集公开数据，不放入公司机密、员工账号或内部资料。
2. 解压部署包。上传解压后根目录的所有文件和文件夹（`collector.py`, `engine.py`, `sources.json`, `requirements.txt`, `data`, `web`, `tests`, `dist`, `.github` 等）。特别注意 `.github/workflows/collect.yml` 必须存在于仓库根目录相应路径；Mac 可用 Command+Shift+. 显示隐藏目录。如果网页批量上传遗漏隐藏目录，在 GitHub 点击 Add file → Create new file，文件名输入 `.github/workflows/collect.yml`，粘贴包内完整 YAML。ZIP 本身直接上传不能运行。
3. 仓库 Settings → Pages → Build and deployment → Source 选 GitHub Actions（不选 Deploy from a branch）。随后 Actions → `Mobility · Collect & Research` → Run workflow。首次可填 `source=didi`，`search_budget=0`，验证单信源；再留空 `source` 跑全套无密钥任务。日期留空为最近14个完整 JST 自然日。默认搜索预算为0，不会主动购买服务。
4. 检查运行日志中的每源 status/fetched/found/checked/new/errors，并检查仓库 `data/ledger.json` 是否增加 `origin=auto` 或 `auto_seen=true` 的真实记录。Actions → 本次运行 → Artifacts → `mobility-dashboard` 下载 HTML 快照。也可从仓库下载 `dist/index.html`。若 Git push 被拒，查看仓库 Settings → Actions → General → Workflow permissions 及分支保护；工作流已声明 contents: write。
5. 重复运行相同时间范围，检查 URL/版本去重、失败不清空历史、数据持久化。定时工作流配置日本时间每日08:17、18:17；GitHub 的计划任务可能延迟，必须查看实际记录。采集成功后同一工作流的 publish 作业会发布当前 HTML 到 GitHub Pages。Pages 和仓库数据都是公开的；仅允许公开、可合法发布的情报，不上传内部资料或凭据。检查 Actions 中 publish 是否成功及 Settings → Pages 的实际站点地址。

## 3. 扩展主动搜索与财务接口

- 在 Brave Search API 官方站点 https://brave.com/search/api/ 创建合适账户与 API Key。费用、套餐、存储条款以供应商为准；不要将密钥写入代码或聊天。GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret，名称 `BRAVE_SEARCH_API_KEY`，Value 填密钥。可先用低预算测试，例如 `source=nikkei`、`search_budget=1`，检查候选与实际请求记录。
- 手动研究单月：`start=YYYY-MM-DD`、`end=YYYY-MM-DD`、`search_budget=123`（若所有站点目标每月各一次）。跨月每个分段需额外预算；`search_budget` 是请求上限，不是结果数量，默认0。按服务额度逐步提高。若希望定时也执行搜索，可在同页 Variables 添加 `DAILY_SEARCH_BUDGET`，默认0；预算不足会轮换目标并记录缺口。
- 如需 EDINET，按金融厅官方 API 注册流程申请密钥，添加同名 secret `EDINET_API_KEY`；工作流参数 `edinet_days` 控制每次最多取几天，默认7。无密钥显示需要配置。JPX/付费研报/登录后实机不可凭配置宣称已接入。
- 日报、周报、月报和指定周期在 HTML 中读取本地台账，一键导出。**离线 HTML 不直接启动云端任务**：先用 Actions 填对应起止日期触发补查，再下载最新 HTML。选择周期后复制周期补查参数。独立核验之前，程序获取的候选只列附录，不进正式群文。当前尚无 AI 独立复核或自动推送。

## 4. 本地开发与测试（不需要用户执行）

Python 3.12/3.13；`pip install -r requirements.txt`，`python -m unittest discover -s tests -v`，`python collector.py --build-only`。联网示例：`python collector.py --source didi --start 2026-12-01 --end 2026-12-09 --search-budget 0`。`--db` 与 `--output` 可指定测试临时文件，避免污染主台账。17项测试为模拟 HTML、RSS/API 响应及数据逻辑，不能证明公网访问成功。

文件：`sources.json` 信源注册表，`collector.py` 旧版抓取基础和建站，`engine.py` 多适配器，`data/seed.json` 人工核对记录，`data/ledger.json` 历史台账、线索、执行状态，`web/template.html` 前端模板，`dist/index.html` 离线网页，`.github/workflows/collect.yml` 云端定时任务。
