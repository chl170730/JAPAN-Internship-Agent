# Conversation Context

这个文件把当前对话沉淀成项目上下文。它不是逐字聊天记录，而是后续开发必须遵守的产品目标、架构方向和已知教训。

## Product Goal

本项目的目标不是写一个普通爬虫，也不是靠用户一个公司一个公司试错后再补规则。

目标是一个本地运行的 internship search agent：

- 用户输入公司名。
- 系统自动解析公司实体和候选官方招聘入口。
- 用户只在必要时确认起始 URL。
- agent 自己抓取、判断、深入链接、审计证据、失败后自我诊断并恢复。
- 最终返回结构化岗位信息，或明确说明 `no_openings_found / unknown / blocked / login_required`。

核心评价标准：

- 省用户时间。
- 优先官网和主流招聘/ATS。
- 宁可返回 `unknown`，也不要把 blog、访谈、就活建议、历史岗位当成开放实习。
- 失败时要解释“检查了哪些页面，为什么没确认”，不能只说 0 jobs。

## Current Lesson

当前系统已经从“LLM 直接点网页”改成了：

```text
Search API
-> 用户确认 source
-> bounded frontier crawler
-> LLM structured decisions
-> deterministic verifier
-> debug report
-> SQLite / web UI
```

这个方向比浏览器 ReAct agent 稳定，但还不够产品级。

目前最大问题是：

- LLM 只是分类器，不是运行控制者。
- verifier 能拒绝脏数据，但拒绝后不会自动触发恢复策略。
- debug report 主要给人看，agent 自己还没有消费它。
- `0 job` 之后没有自动进入诊断和二次搜索。
- 一些修复仍然表现为“为某个失败页面加规则”，这和普通爬虫 workflow 太接近。

后续重构重点不是继续加更多公司特例，而是加入自动诊断和恢复循环。

## Desired Agent Architecture

目标架构应该包含这些角色：

```text
Company Resolver
  - 解析公司正式名称、别名、日文名、集团/子公司关系
  - 通过 Search API 找官网和招聘入口

Crawl Orchestrator
  - 管理 priority frontier
  - 控制深度、页数、跨域、ATS 白名单
  - 执行 httpx 抓取和 Playwright fallback

Decision Engine
  - 生成 query
  - 排序 search results
  - 选择下一批链接
  - 页面分类
  - 结构化抽取岗位

Evidence Verifier
  - 决定候选岗位是否能入库
  - 拒绝 blog、访谈、泛招聘页、历史关闭项目、非技术类 internship

Run Inspector
  - 读取本次 crawl trace、link decisions、rejected candidates、evidence
  - 判断 0 job 是真没有，还是 crawler 没深入/抽取失败/入口错误

Recovery Planner
  - 根据 Run Inspector 的诊断选择下一步动作
  - 例如 expand frontier、try sibling links、try parent URL、rerank links、search site-specific query、use browser rendering

Agent Orchestrator
  - 执行 crawl -> verify -> inspect -> recover 循环
  - 直到 found / no_openings / unknown / blocked / limit reached
```

## Required Recovery Loop

当一次 run 得到 0 job 时，不能直接结束。agent 应该自动检查：

- 页面是否出现了实习信号，例如 `インターンシップ / internship / 2028年入社向け / 募集期間 / 応募受付期間`。
- 页面是否出现了详情入口，例如 `詳細はこちら / VIEW MORE / event / internship / entry`。
- 是否有被 verifier 拒绝的候选；拒绝原因是页面真脏，还是 extractor 太泛。
- frontier 是否因为链接评分过低、跨域限制、深度限制而没有进入关键子页。
- 是否需要从 start URL 回退到 parent/root，或从 root 进入 sibling 子页。
- 是否需要 site-specific search，例如 `site:corp.example.co.jp/careers/graduates/event 2028 インターンシップ エンジニア`。
- 是否是 JS-heavy 页面，需要 Playwright fallback。

恢复动作应该是结构化的，例如：

```text
expand_frontier_from_high_signal_links
try_parent_url
try_sibling_event_pages
rerun_link_selection_with_lower_threshold
site_search_for_internship_details
render_with_playwright
mark_no_openings_with_evidence
mark_unknown_with_checked_urls
```

## Important Failure Examples

### NRI Entity Resolution

用户输入 `NRI` 时，应识别为 `野村総合研究所`，不能跑到无关公司。

需要支持：

- 英文缩写。
- 日文正式名。
- 集团官网和招聘子站之间的桥接，例如 `www.nri.com` -> `working.nri.co.jp`。

### NRI Internship Parent Page

`/recruit/2028/contents/internship/` 这类父级 URL 不能只看当前页。

需要：

- 自动补同年度 root：`/recruit/2028/`。
- 进入 IT/DX/Security 等课程详情。
- 如果链接抽不到，保守地从课程块拆分技术类 internship。
- 跳过纯咨询/业务类课程。

### Rakuten Mixed Engineer Page

`https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/` 是混合页面：

- 页面上方有 2028 入社向け internship。
- 包含 `夏の陣`、`Rakuten TECH Camp` 等子详情入口。
- 页面下方也有 2027 `募集終了` 和历史岗位说明。

agent 不应因为看到 `募集終了` 或抽到泛化候选就停止；它应该继续进入详情页。

### English Search Drift

日本招聘搜索不应默认用英文 `careers internship software engineer`。

默认 query 应偏日文招聘语境：

- `採用`
- `新卒`
- `インターンシップ`
- `エンジニア`
- `技術職`
- `2028卒 / 2027卒 / 2029卒`

### Source Quality

不允许把以下内容当作 authoritative source：

- 个人经验 blog。
- 论坛帖子。
- 采访/社員紹介。
- 就活建议。
- salary/review/口コミ 页面。

discovery source 只能用于发现候选链接，最终必须回到官网或主流 ATS/招聘站确认。

## Engineering Rules

- 不要让 LLM 直接 click、猜 selector、控制 DOM。
- LLM 只能输出可验证的结构化 JSON。
- 程序负责 URL 访问、队列、去重、限制、入库。
- 每个修复都要补测试。
- 每个常见失败都要写入 `bugs.md`。
- false positive 比 false negative 更糟。
- 页面状态必须允许 `found_openings / no_openings_found / recruiting_page_found_but_no_specific_openings / unknown / blocked / login_required / error`。
- `no_openings_found` 必须有强关闭或无募集证据，不能只是没有抽到岗位。

## Next Major Refactor

下一次大重构应优先实现：

1. `RunInspector`
2. `RecoveryPlanner`
3. `AgentOrchestrator`
4. 对 0 job 自动二次恢复
5. 在 `/runs/{id}` 中展示 recovery attempts
6. CLI 支持查看 agent 自诊断：

```bash
python -m app.cli explain-run RUN_ID
python -m app.cli recover-run RUN_ID
```

这一层做完后，项目才真正从“规则爬虫 + LLM 辅助”升级成“能自我诊断的招聘搜索 agent”。
