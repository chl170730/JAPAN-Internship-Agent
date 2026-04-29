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
- 只有模型 endpoint 不可达、超时、连接失败这类 transport failure 才会禁用本轮后续 LLM 调用。
- 单次 JSON/schema 输出错误只对当前步骤 fallback，不再禁用整轮 LLM。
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

## 17. 审计器允许招聘经验/就活建议页作为岗位入库

现象：

- `/jobs` 出现 `採用担当者の本音` 这类页面。
- Evidence 是就活建议、採用担当者访谈、学生参加インターンシップ的建议，并不是一个开放岗位或实习项目。
- 页面被错误标成 `SE / open`，因为正文里同时出现了 `インターンシップ`、日本招聘站上下文和技术相关词。

原因：

- 旧 `EvidenceVerifier` 只审了“文本是否包含日本 + 实习 + 技术 + 非关闭”。
- 没有审“页面本身是不是岗位/项目详情页”。
- 没有拒绝招聘内容页、员工故事、访谈、就活建议、泛招聘 landing page、404 页面。

当前修复：

- `EvidenceVerifier` 新增页面真实性审计：
  - 拒绝 `採用担当者の本音 / 就活 / アドバイス / 社員紹介 / インタビュー / コラム / blog / topics / people / special` 等内容页。
  - 拒绝 `Job Categories / Students & New Graduates / Internship 2026 / Not Found` 等泛标题。
  - 要求标题能识别出技术岗位或实习项目，例如 `ITソリューションコース / DXエキスパートコース / Rakuten TECH Camp`。
  - 要求页面有申请、截止、募集要項、応募資格、JD Code、開催期間等 opening/program-detail 证据。
  - `unknown` 状态如果没有强申请/截止证据，不允许入库。
- 新增离线审计清理命令：

```bash
python -m app.cli audit-jobs
python -m app.cli audit-jobs --prune
```

本次清理结果：

- 清掉 7 条旧脏数据。
- 当前数据库只剩 5 条，全部通过审计：
  - NRI 3 条
  - Rakuten 2 条

验证：

```bash
pytest -q
python -m app.cli audit-jobs
python -m app.cli stats
```

相关测试：

- `test_verifier_rejects_recruiter_advice_page_even_when_it_mentions_internships`
- `test_verifier_rejects_generic_recruiting_landing_page_as_job`

## 18. 搜索 query 使用英文语境导致候选站点偏英文/偏海外

现象：

- 输入日本公司后，搜索候选里出现大量英文 careers 页面、海外页面或泛英文招聘页。
- query 里有 `Japan internship software engineer careers`、`machine learning internship Japan` 这类欧美招聘语境。
- 按欧美直觉搜 `2027 internship` 不稳定，但日本公司经常按 `2028卒 / 2027卒` 这种毕业年份发布インターン情報。

原因：

- 旧 query 同时生成英文和日文，且 deterministic fallback 里英文 query 占比过高。
- Search API 即使设置日本区域，也会因为英文 query 返回英文站点。
- 日本招聘周期更常见关键词是 `新卒 / 2028卒 / 2027卒 / 採用 / インターンシップ / 技術職`。

当前修复：

- LLM query prompt 改成日文招聘语境，不再要求 English/Japanese 混合。
- deterministic query 删除英文 `careers internship software engineer`。
- 默认 query 覆盖：
  - `2028卒 インターンシップ エンジニア`
  - `2028年卒 インターンシップ 技術職`
  - `2027卒 インターンシップ エンジニア`
  - `2029卒 インターンシップ エンジニア`
  - `新卒採用 インターンシップ 技術職`
  - `機械学習 / AI エンジニア インターンシップ`
- 对 LLM 生成的英文-only query 做过滤。
- Brave Search 语言从 `en` 改为 `ja`。
- 搜索候选排序提高 `.co.jp/.jp`、`採用`、`新卒`、`インターン`、`2028卒/2027卒/2029卒` 权重。

验证：

```bash
pytest -q
```

相关测试：

- `test_graduation_year_queries_follow_japanese_recruiting_cycle`
- `test_deterministic_queries_are_japanese_recruiting_queries`
- `test_llm_generated_english_only_queries_are_filtered_out`

## 19. 父级 internship URL 无法回退到年度 root / 子详情页

现象：

- 用户把 NRI 的 `/recruit/2028/contents/internship/` 这类父级 internship path 作为 source。
- 页面本身可能不可抓、内容不足或没有显式 `<a href>` 链接。
- 直接使用 `/contents/internship/it/`、`/dx/`、`/security/` 子页面可以找到岗位，但父路径入口找不到。

原因：

- 旧 frontier 只把用户确认 URL 作为唯一初始入口。
- 没有从 `/recruit/<year>/contents/internship/` 自动补同年度 `/recruit/<year>/`。
- 链接提取只读 `<a href>`，无法读取卡片式 `data-href / data-url / onclick location.href`。
- 没有“父级年度页课程块拆分”的保底逻辑。

当前修复：

- start URL expansion：
  - `/recruit/2028/contents/internship/`
  - 自动补 `/recruit/2028/`
  - debug notes 记录 `expanded_start_url: ... (cohort root fallback from internship path)`。
- link extraction 支持：
  - `data-href`
  - `data-url`
  - `data-link`
  - `onclick="location.href='...'"`
  - `window.open('...')`
- link scoring 提高以下课程链接优先级：
  - `/contents/internship/`
  - `VIEW MORE`
  - `IT SOLUTION`
  - `DX EXPERT`
  - `SECURITY`
  - `ITソリューション`
  - `DXエキスパート`
  - `セキュリティ`
- 新增 `CourseIndexExtractor`：
  - 父页没有成功排入课程详情链接时触发。
  - 能从 NRI 年度 root 课程块保底抽出 IT/DX/Security。
  - 明确拒绝 `経営戦略コンサルティングコース`，记录 `non-technical consulting course`。
  - 保底候选仍必须经过 `EvidenceVerifier`。

验证：

```bash
pytest -q
python -m app.cli audit-jobs
```

相关测试：

- `test_internship_parent_url_expands_to_cohort_root`
- `test_parent_internship_url_falls_back_to_root_and_course_index`
- `test_course_index_extracts_technical_courses_and_skips_consulting`
- `test_extract_links_reads_card_data_and_onclick_urls`

## 20. NRI 集团官网 career 页跨域到 working.nri.co.jp 被拒绝

现象：

- 使用 `https://www.nri.com/jp/career.html` 作为 source 时找不到 internship。
- 该页面明明链接到 `working.nri.co.jp` 的 `2028年新卒採用サイト`，并写有夏期インターンシップ募集開始。
- 直接使用 `working.nri.co.jp/recruit/2028/` 或子页面可以找到岗位。

原因：

- 旧 crawler 只允许同站点或白名单 ATS。
- `nri.com` 和 `working.nri.co.jp` root domain 不同，被当成无关跨站链接拒绝。
- 进入 `working.nri.co.jp` 后，后续子链接仍用原始 `nri.com` 做同站判断，也可能被继续拒绝。

当前修复：

- link allowlist 改为同时判断：
  - 是否与原始 start URL 同站或 ATS 白名单；
  - 是否与当前页面同站或 ATS 白名单；
  - 是否是官方招聘桥接域名。
- 官方招聘桥接域名规则：
  - link text / URL 必须包含 `採用 / 新卒 / インターン / recruit / career / 2028` 等招聘信号；
  - 起始域名、当前域名、目标域名或公司名必须共享公司 token，例如 `nri`；
  - 拒绝 salary/review/口コミ/news/press 等噪声。
- NRI corporate career page 现在可以进入 `working.nri.co.jp/recruit/2028/`，再通过课程详情链接或课程索引保底抽取技术 internship。

验证：

```bash
pytest -q
python -m app.cli audit-jobs
```

相关测试：

- `test_nri_corporate_career_page_can_bridge_to_working_recruit_site`

## 21. Rakuten 工程师新卒页有实习信息但显示 0 job

现象：

- Source URL 是 `https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/`。
- 页面上方写有 `2028年入社向け`、`夏のインターンシップ`、`夏の陣`、`Rakuten TECH Camp`、募集期間和エントリー入口。
- 页面下方同时包含 `2027年入社向け 募集終了`、过往募集ポジション和大量工程师职位说明。
- 系统显示 `recruiting_page_found_but_no_specific_openings: 0 job(s)`。

原因：

- 该页不是单一岗位详情页，而是“工程师新卒招聘索引 + 当前实习入口 + 历史岗位说明”的混合页面。
- 旧分类容易把它当成 `job_detail`，抽出一个泛化或已关闭候选后就提前停止。
- 因为提前停止，frontier 没继续进入真正的子详情页，例如 `natsunojin-2028joiners` 和 `rakuten-tech-camp-2028joiners`。

当前修复：

- 对包含 `エンジニア新卒採用 / 2028年入社向け / 短期・長期インターンシップ / 詳細はこちら / 募集終了` 混合信号的页面，强制归类为 `internship_program`，动作改为 `select_next_links`。
- 即使 LLM 把该类页面误判成 `job_detail` 或 `no_openings`，分类 guard 也会把它拉回“继续找子链接”的路径。
- pipeline 不再因为“抽到了候选”就停止；只有候选通过 `EvidenceVerifier` 后，详情页才允许提前停止。被审计拒绝的候选会继续走 link frontier。
- Rakuten event/detail 链接如 `夏の陣詳細はこちら`、`Rakuten TECH Camp詳細はこちら` 会被选入 frontier，新闻等无关链接不会进入。

验证：

```bash
pytest -q
python -m app.cli audit-jobs
```

相关测试：

- `test_rakuten_engineer_recruiting_page_is_treated_as_internship_index`
- `test_rakuten_engineer_event_links_are_selected_from_mixed_index`
- `test_rejected_job_detail_candidate_does_not_stop_link_frontier`

## 22. 本地模型看起来“上下文丢失”或无法理解结构化爬虫数据

现象：

- 页面和链接已经被 crawler 抽成结构化数据，但 LLM 排序/分类/选链接不稳定。
- 某一步 LLM 返回了不合法 JSON 或 schema validation error 后，后续页面判断都像没有使用 LLM。
- 用户感知像是“本地模型上下文丢失”。

原因：

- 本地 OpenAI-compatible chat 调用本来就是无状态的；每一步必须把需要的结构化上下文完整传入。
- 旧代码在 `rank_search_results` 和 `select_links` 中把 Python `dict` 用 `str(user)` 发给模型，不是合法 JSON，例如单引号、Python 布尔值、对象 repr 都会降低模型对结构的理解。
- 旧错误处理把所有异常都当成 LLM 不可用；一次 schema/JSON 输出错误会导致 `llm_disabled=True`，本轮公司后续步骤全部退回 deterministic fallback。

当前修复：

- 所有 LLM 输入统一通过 `_json_payload()` 序列化为合法 JSON，保留日文字符。
- 每个 LLM payload 都带 `task` 字段，例如：
  - `generate_japanese_recruiting_queries`
  - `rank_search_results`
  - `classify_crawled_page`
  - `select_frontier_links`
  - `extract_verified_job_candidates`
- page classification 输入现在包含 `links_preview`，让模型能看到当前页有哪些详情入口。
- job extraction 输入包含页面链接，方便模型选择申请 URL 或识别详情页。
- transport failure 才禁用本轮后续 LLM；单次 JSON/schema 错误只让当前步骤 fallback，后续步骤仍可继续调用 LLM。

验证：

```bash
pytest -q
```

相关测试：

- `test_json_payload_is_valid_json_not_python_repr`
- `test_schema_error_does_not_disable_later_llm_decisions`
- `test_transport_failure_disables_later_llm_calls_in_same_run`

## 23. 无法判断是本地基座模型弱，还是 crawler/link extraction 弱

现象：

- Rakuten 页面仍然有抓取问题时，很难判断失败来自哪里。
- 可能是本地模型没有理解页面结构，也可能是 crawler 根本没有抽到关键链接。
- 只看最终 `0 job` 无法区分“模型能力问题”和“页面抓取/链接提取问题”。

原因：

- 旧系统只用一个本地模型路径，没有 API 模型对照组。
- Debug report 记录了 crawler 过程，但没有一个命令把同一份页面输入同时喂给本地模型和更强 API 模型。
- 没有把 `link_count / selected_links / extracted_jobs / verifier reasons` 并排比较。

当前修复：

- LLM 客户端改为 OpenAI-compatible，可配置本地模型和远端 API 模型。
- 新增 API probe 配置：

```env
API_LLM_BASE_URL=
API_LLM_MODEL=
API_LLM_API_KEY=
API_LLM_TIMEOUT=30
```

- 新增诊断命令：

```bash
python -m app.cli llm-probe-url "https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/" --company Rakuten --provider both
```

- 输出会包含：
  - page fetch summary
  - link count 和 links sample
  - local/API 的 page classification
  - local/API 的 selected links
  - local/API 的 extracted jobs
  - verifier accepted/rejected reasons
  - comparison status，例如 `api_stronger_on_link_selection` 或 `api_stronger_on_extraction`

判断方式：

- API 能选出 Rakuten internship detail links，本地不能：本地基座模型/上下文能力是主要嫌疑。
- 两边都选不出，但 `links_sample` 里没有关键链接：crawler/link extraction 是主要嫌疑。
- 两边都能选链接但都不入库：extractor/verifier 或详情页二跳流程是主要嫌疑。

验证：

```bash
pytest -q
```

## 快速排查命令

```bash
python -m app.cli status
python -m app.cli stats
python -m app.cli resolve "NRI" --force
python -m app.cli crawl-source 1
python -m app.cli collect
python -m app.cli audit-jobs
pytest -q
```
