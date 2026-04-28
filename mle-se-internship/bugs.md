# 常见 Bug 记录

这个文件记录本项目已经遇到、容易复发、或调试成本较高的问题。新增 bug 时请优先写清楚：现象、原因、修复方式、验证方式。

## 1. 所有公司都显示找不到岗位

现象：

- `/jobs` 一直为空。
- crawl run 状态是 `recruiting_page_found_but_no_specific_openings`。
- evidence 里能看到招聘页内容，但 `jobs_found = 0`。

常见原因：

- 日本官网只写日文和 `.co.jp`，没有显式 `Japan / Tokyo`，旧逻辑误判为非日本岗位。
- `インターンシップ` 出现在导航或正文较后位置，强度不足时被漏掉。
- 页面被识别成 `internship_program` 后只继续找链接，没有抽取详情页。

当前修复：

- `has_japan_context()` 支持 `.co.jp / .jp + 日文内容`。
- `新卒向け / 採用サイト / 2028 / graduate` 链接提高 frontier 优先级。
- `/contents/internship/...` 类型 URL 优先识别为详情页。

验证：

```bash
python -m app.cli crawl-source 1
python -m app.cli stats
pytest -q
```

## 2. 真实实习详情页被误判成 login_required

现象：

- evidence 中页面内容明明包含 `応募受付期間`、`インターンシップ`。
- kind 却显示 `login_required`。
- 岗位没有入库。

原因：

- 日本招聘页通常会在顶部导航放 `My Page / ログイン`。
- 旧逻辑只要页面出现登录词就停止该分支。

当前修复：

- 先判断页面是否有公开实习内容。
- 只有没有公开目标内容时，`ログイン / sign in` 才会触发 `login_required`。

验证：

```bash
pytest -q
```

相关测试：

- `test_login_navigation_does_not_hide_public_internship_detail`

## 3. 员工访谈页被误收成实习岗位

现象：

- `/jobs` 里出现员工介绍、culture、interview 页面。
- 标题类似 `インストラクター×新入社員`。
- 状态多为 `unknown`，apply_url 指向访谈页。

原因：

- 页面导航里有 `インターンシップ`。
- 正文中又有 `エンジニア`，旧 fallback 误以为是目标岗位。

当前修复：

- `has_strong_internship_context()` 要求标题、URL、或正文开头有强实习信号。
- `people_culture / interview / woman / 社員紹介 / culture` 链接降权。
- source 刷新时会删除该 source 下本轮没有再次发现的旧岗位，避免脏数据残留。

验证：

```bash
pytest -q
python -m app.cli crawl-source <source_id>
```

相关测试：

- `test_employee_story_page_is_not_treated_as_internship_job`

## 4. 公司入口页能打开，但 crawler 不继续深入

现象：

- checked_urls 只有官网首页或招聘首页。
- 首页存在 `2028年卒向け採用サイト`、`new graduate`、`採用サイト` 等链接。
- frontier 没有继续访问下一层。

原因：

- 链接评分低于 `MIN_LINK_SCORE`。
- 招聘入口链接不一定包含 `internship`，但它是通往实习页的关键路径。

当前修复：

- `採用サイト / 新卒向け / new graduate / graduate / 2027 / 2028 / 2029` 增加权重。

验证：

```bash
python -m app.cli crawl-source <source_id>
```

相关测试：

- `test_new_graduate_recruiting_link_enters_frontier`

## 5. LLM 返回 JSON 但 schema 不完全合法

现象：

- run errors 里出现 Pydantic validation error。
- 例如 `recommended_action` 返回了 `extract_jobs|select_next_links`。
- 之后 pipeline 切到 deterministic fallback。

原因：

- 本地模型有时会把 schema 里的枚举说明原样拼接返回。

当前修复：

- `_coerce_page_classification()` 会把组合枚举拆开，选择第一个合法 action。
- 如果无法修复，就用页面类型推导默认 action。

验证：

```bash
pytest -q
```

## 6. LLM 不可用导致每个页面都等待超时

现象：

- 确认 URL 后页面长时间没有响应。
- 每个页面分类/抽取都等待一次本地模型超时。

原因：

- 本地模型未启动、模型名错误、或 OpenAI-compatible endpoint 不可达。

当前修复：

- `LOCAL_LLM_TIMEOUT` 默认降为 12 秒。
- 一轮 pipeline 内第一次 LLM 调用失败后，后续直接使用 deterministic fallback。
- `MAX_SECONDS_PER_COMPANY` 限制单公司最长抓取时间。

建议配置：

```env
LOCAL_LLM_OPENAI_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_LLM_MODEL=qwen2.5:7b-instruct
LOCAL_LLM_TIMEOUT=12
LLM_REQUIRED=0
MAX_SECONDS_PER_COMPANY=90
```

## 7. Tavily / Search API 配了但仍然找不到候选 URL

现象：

- `resolve` 返回 `no_candidates`。
- notes 出现 `Search failed` 或候选都是无关站点。

排查：

1. 确认根目录 `.env`：

```env
SEARCH_PROVIDER=tavily
TAVILY_API_KEY=你的key
```

2. 修改 `.env` 后必须重启服务。

3. 查看当前配置：

```bash
python -m app.cli status
```

4. 强制重新搜索，绕过 confirmed cache：

```bash
python -m app.cli resolve "公司名" --force
```

## 8. 页面看起来还是旧结果

现象：

- 后端修了，但浏览器里还是旧岗位或旧状态。
- 不同端口显示结果不一致。

原因：

- 旧 uvicorn 进程还在旧端口运行。
- 数据库中残留旧 run 或旧 jobs。

处理：

- 使用最新启动端口，例如当前常用：

```bash
python -m app.cli serve --port 8024
```

- 必要时清空数据库：

```bash
python -m app.cli reset-db --confirm-clear-database
```

注意：清库会删除 confirmed sources、jobs、runs。

## 9. “开放中”状态误判

现象：

- 过期岗位仍显示 `open`。
- 或公开页面显示申请期，却状态是 `unknown`。

原因：

- 当前 fallback 主要看 `応募 / エントリー / apply / 募集` 与关闭词。
- 日期解析还不够强，尤其是日文日期和跨年项目。

待改进：

- 增加日期解析器，解析 `応募受付期間`。
- 用当前日期判断 deadline 是否已经过去。
- 将 `status_reason` 明确展示在网页端。

建议测试样例：

- `2026.4.1（水）～2026.6.2（火）正午締切`
- `受付終了`
- `現在募集はありません`

## 10. 纯咨询 / business 岗位误入 SE

现象：

- 咨询 course 被分类为 SE。

原因：

- 页面中出现 `インターンシップ`，并且招聘站整体有技术导航词。

当前修复：

- 标题为纯 `コンサルティング` 且没有 `IT / DX / AI / セキュリティ / エンジニア / データ / ソリューション` 时不入库。

相关测试：

- `test_pure_consulting_course_is_not_se_internship`

## 11. 一个分支关闭被误判为整家公司没有岗位

现象：

- 公司明明有开放实习，但 run 结果是 `no_openings_found`。
- checked_urls 里有多个页面，其中某个页面 evidence kind 是 `no_openings`。
- 例如 Rakuten 的 `graduates/recruit_engineer/` 页面包含 `募集終了`，但 `graduates/event/` 里还有开放的工程实习。

原因：

- 旧逻辑只要任意页面出现 `募集終了 / closed`，最终就可能把整家公司判成 `no_openings_found`。
- 对招聘站来说，关闭信号应该是“分支级”的，不应该自动升级为“全站级”。

当前修复：

- 只有 frontier 已经耗尽时，`no_openings` evidence 才会升级为公司级 `no_openings_found`。
- 如果还有未访问候选 URL，结果会保持 `recruiting_page_found_but_no_specific_openings` 或继续抓取。

验证：

```bash
python -m app.cli crawl-source 2
```

## 12. 混合开放/关闭的 internship 列表页被整页关闭

现象：

- Rakuten `INTERNSHIP` 列表页同时包含：
  - `エンジニア職 募集中 Rakuten TECH Camp`
  - `ビジネス職 募集終了 Rakuten Summer/Winter Internship`
- 旧逻辑看到 `募集終了` 后直接标记整个列表页为 `no_openings`。

原因：

- 列表页经常同时展示开放项目和历史项目。
- page-level close rule 不能只看一个关闭词。

当前修复：

- 页面同时有 `募集中 / 応募 / ENTRY` 和 `募集終了` 时，不再直接 `no_openings`。
- 继续选择详情链接，让每个详情页单独判断。

相关测试：

- `test_mixed_open_and_closed_internship_list_is_not_no_openings`

## 13. event / internship 详情页被当成列表页，导致不抽取岗位

现象：

- crawler 已经访问到类似：
  - `/careers/graduates/event/rakuten-tech-camp-2028joiners/`
  - `/careers/graduates/event/natsunojin-2028joiners/`
- evidence 显示页面有开放实习内容，但 jobs 仍为空。

原因：

- 详情页正文里包含 `VIEW MORE / COURSE / PROGRAM`，旧逻辑把它误判成 `internship_program` 列表页。
- pipeline 对 `internship_program` 默认继续找链接，不抽取岗位。

当前修复：

- `/graduates/event/<slug>/`
- `/graduates/internship/<slug>/`
- `/contents/internship/<slug>/`

这些 URL 模式优先按 `job_detail` 处理。

相关测试：

- `test_graduate_event_detail_url_extracts_job_even_with_view_more_words`
- `test_internship_course_url_is_detail_even_when_text_mentions_course`

## 14. event/internship 链接优先级太低，被 topics/people/projects 消耗页面额度

现象：

- checked_urls 里大量是：
  - `/topics/...`
  - `/feature/...`
  - `/people/...`
  - `/projects/...`
- 真正的 `/graduates/event/...` 还留在 frontier 里没访问。

原因：

- `MAX_PAGES_PER_COMPANY=15` 时，大型招聘站噪声链接太多。
- topics/people/project 页面也含工程关键词，旧评分过高。

当前修复：

- 默认 `MAX_PAGES_PER_COMPANY` 提高到 `30`。
- `/graduates/event`、`/graduates/internship`、`Tech Camp`、`夏の陣`、`長期インターン` 增加权重。
- `/topics/`、`/feature/`、`/projects/`、`/people/`、`社員インタビュー`、`プロジェクト紹介` 降权。

相关测试：

- `test_graduate_event_links_are_prioritized_over_story_links`

## 15. 全站导航技术词污染 business internship

现象：

- Business internship 页面被误收成 `SE`。
- 例如页面标题是 `Rakuten Winter Internship 2026`，正文主内容是 business，但全站导航里有 `エンジニア / Rakuten AI / 開発`。

原因：

- 旧 fallback 使用整页文本分类，包含顶部全站导航。
- `開発` 单独作为技术词过宽，会误伤 `事業開発 / 商品開発`。

当前修复：

- 抽取时优先使用主内容区域 `_focused_page_text()`。
- 从 SE 词表移除单独的 `開発`。
- `ビジネス職 / business` 页面如果没有强技术信号，会被拒收。

相关测试：

- `test_business_only_internship_is_not_se_from_generic_development_words`

## 16. 采集 agent 找不到岗位时缺少可诊断证据

现象：

- 用户只看到 `0 jobs` 或 `recruiting_page_found_but_no_specific_openings`。
- 无法判断是搜索入口错了、frontier 没进去、页面分类错了、链接没选中、还是岗位候选被误拒绝。
- 调试依赖人工重新抓页面和猜测代码分支，复发成本很高。

原因：

- 旧架构只有最终 outcome，没有把页面访问、链接选择、候选岗位验证过程结构化入库。
- LLM 和 deterministic fallback 的职责边界虽然变清楚了，但没有一个独立 verifier/debug reporter 做产品级观测。

当前修复：

- 新增 `EvidenceVerifier`，在岗位入库前校验日本上下文、实习上下文、SE/MLE/Agent 分类、关闭信号和最低置信度。
- 新增运行级 debug report，记录：
  - page visits
  - link decisions
  - job candidate accept/reject reasons
  - open/close signals
  - frontier leftovers
  - why_no_jobs
- 新增 SQLite 追踪表：
  - `crawl_page_visits`
  - `crawl_link_decisions`
  - `crawl_job_candidates`
  - `crawl_debug_summaries`
- 新增 CLI：

```bash
python -m app.cli runs
python -m app.cli debug-run RUN_ID
```

- 新增网页运行详情页：

```text
/runs/{run_id}
```

验证：

```bash
pytest -q
python -m app.cli crawl-source <source_id>
python -m app.cli runs
python -m app.cli debug-run <run_id>
```

相关测试：

- `test_resolve_confirm_and_crawl`
- `test_verifier_accepts_evidence_backed_open_japan_internship`
- `test_verifier_rejects_closed_candidate_even_if_it_mentions_engineering`
- `test_verifier_rejects_non_target_category`

## 快速排查命令

```bash
python -m app.cli status
python -m app.cli stats
python -m app.cli resolve "NRI" --force
python -m app.cli crawl-source 1
python -m app.cli collect
pytest -q
```
