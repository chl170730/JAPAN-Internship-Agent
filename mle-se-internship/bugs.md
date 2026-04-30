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

## 24. 网页端无法选择正式抓取使用本地模型还是远端模型

现象：

- `.env` 能配置 API 模型，但主 crawler 默认仍只走本地模型。
- 远端模型只能通过 `llm-probe-url` 做诊断，不能从网页上切换正式 resolve/refresh/collect 的 decision model。
- 用户无法在网页看到当前 active model provider 和两个 endpoint 状态。

原因：

- `DecisionEngine` 默认硬编码 `LocalLLM`。
- Web app 每次创建 pipeline 时只传固定 settings，没有运行时 provider state。
- `/companies` 页面只显示本地模型配置。

当前修复：

- 新增 `DECISION_LLM_PROVIDER=local|api` 作为默认 provider。
- `DecisionEngine` 根据 `settings.decision_llm_provider` 选择 `LocalLLM` 或 API LLM。
- `/companies` 页面新增 Decision Model 下拉框，可以在 `Local` 和 `Remote API` 间切换。
- 新增 API：

```bash
GET /api/model-provider
POST /api/model-provider
```

- 网页状态区显示：
  - 当前 active provider
  - Local model endpoint/link
  - Remote API endpoint/link
  - `/api/status` 状态链接
- 如果 API 配置不完整，网页切换到 Remote API 会返回明确错误。

验证：

```bash
pytest -q
```

## 25. 本地 LLM 返回非 JSON 时只显示 `Expecting value`，无法诊断真实输出

现象：

- `llm-probe-url` 中本地模型不再超时后，仍然在分类、选链接、抽取岗位阶段失败。
- 错误只显示 `Expecting value: line 1 column 1 (char 0)`，看不出模型是空响应、解释文本、markdown，还是 provider 不支持 JSON mode。
- 系统因此回退到 deterministic fallback，用户很难判断是 crawler、verifier 还是基座模型能力问题。

原因：

- OpenAI-compatible 调用没有启用可配置 JSON mode。
- prompt 对“只能输出一个 JSON object”的约束不够集中。
- `parse_json()` 直接暴露底层 `JSONDecodeError`，没有记录 raw response preview。
- 本地模型第一次输出非 JSON 后没有做受控 JSON repair。

当前修复：

- 新增配置：

```bash
LLM_JSON_MODE=auto
LLM_RAW_PREVIEW_CHARS=500
LLM_REPAIR_JSON=1
```

- `json_chat()` 默认发送 `response_format: {"type": "json_object"}`；如果 provider 返回 400/422 且为 `auto`，自动重试一次不带 `response_format`。
- 所有 JSON prompt 统一追加硬约束：输出必须以 `{` 开始、以 `}` 结束，不能输出 markdown、解释文本或空响应。
- 新增 `LLMInvalidJSON`，错误中包含：
  - `content_length`
  - `raw_preview`
  - `finish_reason`
- 第一次非 JSON 响应后追加一次 repair prompt，要求同一模型把上一轮输出转成严格 JSON；repair 失败才回退。
- `llm-probe-url` 输出新增：
  - `llm_diagnostics`
  - `llm_diagnostics_history`
  - `llm_notes`
- `/api/status` 显示：
  - `llm.json_mode`
  - `llm.repair_json`
  - `llm.raw_preview_chars`

验证：

```bash
pytest -q
python -m app.cli audit-jobs
python -m app.cli llm-probe-url "https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/" --company Rakuten --provider local
```

## 26. Rakuten live page fetch 失败时无法隔离 LLM 格式问题和网页访问问题

现象：

- Rakuten 页面真实抓取失败时，`llm-probe-url` 无法继续验证本地/远端模型是否能正确分类页面、选择 internship detail links、输出严格 JSON。
- 用户只能看到“页面打不开”或空结果，无法判断是 fetcher/network 失败，还是 LLM 没有按 schema 返回。

原因：

- 之前只有 live URL probe，测试路径强依赖外网页面可访问。
- 没有一个保存下来的“真实爬虫返回值” fixture 可以直接喂给 LLM 决策层。
- 线上页面打不开时，LLM contract test 被 fetch 阶段挡住。

当前修复：

- 新增 Rakuten crawler fixture：

```bash
app/config/fixtures/rakuten_recruit_engineer.json
```

- fixture 模拟 `PageFetcher` 成功返回的 `FetchedPage`：
  - `final_url`
  - `title`
  - `text`
  - `links`
  - `http_status`
- 新增命令：

```bash
python -m app.cli llm-fixture-probe rakuten --provider local
python -m app.cli llm-fixture-probe rakuten --provider api
```

- 该命令绕过真实网页访问，直接测试：
  - page classification 是否是 `internship_program`
  - link selection 是否选中两个 2028 internship detail links
  - 是否输出合法 JSON
  - 是否触发 JSON repair
  - raw preview / diagnostics 是否可见
- 新增 pytest：

```bash
pytest -q tests/test_llm_fixture_contract.py
RUN_LLM_CONTRACT_TESTS=1 LLM_CONTRACT_PROVIDER=local pytest -q tests/test_llm_fixture_contract.py
```

验证：

```bash
pytest -q
python -m app.cli llm-fixture-probe rakuten --provider local
```

## 27. 300 秒超时容易被误判成模型能力不足

现象：

- 用户把 `LOCAL_LLM_TIMEOUT` 提高到 300 秒后，仍然看到 LLM 调用失败。
- 失败原因可能是：
  - Ollama 根本没有监听 `127.0.0.1:11434`
  - 模型没有安装
  - 模型在加载或推理时超时
  - 模型响应了但没有输出 JSON
- 这些情况如果只看“超时/失败”，容易被误判成“模型能力不够”。

当前修复：

- 新增健康检查命令：

```bash
python -m app.cli llm-health --provider local
python -m app.cli llm-health --provider api
```

- 本地模型健康检查会先访问 Ollama native endpoint：

```bash
http://127.0.0.1:11434/api/tags
```

- 然后再用 OpenAI-compatible `/v1/chat/completions` 做一个最小 JSON prompt。
- 输出会明确区分：
  - `endpoint_reachable=false`：服务没连上，不是模型能力问题
  - `chat_json_ok=false` 且 raw preview 可见：模型格式问题
  - `ReadTimeout`：服务接到请求但没有在超时内回答，可能是模型加载/资源/模型过慢

验证：

```bash
pytest -q
python -m app.cli llm-health --provider local
```

## 28. 本地 LLM 返回近义 page_type 或错误 action 时被整步 fallback

现象：

- Rakuten live probe 在 300 秒配置下已经能跑通本地 LLM，但分类阶段返回了 `page_type="job_posting"`。
- `job_posting` 语义上接近 `job_detail`，但不在系统枚举里，导致 Pydantic validation error，整步退回 deterministic fallback。
- fixture probe 里本地 LLM 能识别 Rakuten internship 内容并抽出岗位，但把父级/混合 index 页的 `recommended_action` 返回成 `extract_jobs`，不符合系统期望的 `select_next_links`。

原因：

- LLM schema 约束已经要求枚举，但小模型仍会输出自然语言近义枚举。
- `_coerce_page_classification()` 只修复了 `recommended_action`，没有修复 `page_type` alias。
- `_guard_page_classification()` 对已识别为 `internship_program` 但 action 错误的 index 页没有强制改回继续进入详情页。

当前修复：

- 为常见 page type alias 增加统一归一化：
  - `job_posting` / `job_page` / `opening` -> `job_detail`
  - `jobs` / `positions` -> `job_list`
  - `recruiting_home` / `career_home` -> `official_recruiting_home`
  - `internship_index` / `internship` -> `internship_program`
- 对确定为 internship index 的页面，无论 LLM 返回 `job_detail`、`internship_program` 还是错误 action，都强制走：

```json
{
  "page_type": "internship_program",
  "recommended_action": "select_next_links"
}
```

验证：

```bash
pytest -q
python -m app.cli llm-fixture-probe rakuten --provider local
```

## 29. 缺少“详情页 -> LLM 抽取岗位 -> verifier 接受”的测试

现象：

- 之前的 Rakuten fixture 主要验证父级 recruiting/index 页面是否能被分类、是否能选中详情页链接。
- 但用户真正关心的是：进入详情页后，LLM 是否能抽出正确岗位并通过 verifier 入库。
- 没有详情页 fixture 时，无法区分：
  - crawler 没进入详情页
  - LLM 在详情页抽取失败
  - verifier 拒绝了 LLM 抽取结果

当前修复：

- 新增详情页 fixture：

```bash
app/config/fixtures/rakuten_tech_camp_detail.json
```

- `llm-fixture-probe` 现在会输出并验证：
  - `extracted_jobs`
  - `verified_jobs`
  - verifier rejection reasons
  - title/category/status/location/deadline/skills/apply_url/evidence 字段是否匹配预期

- 新增命令：

```bash
python -m app.cli llm-fixture-probe rakuten-tech-camp-detail --provider local
python -m app.cli llm-fixture-probe rakuten-tech-camp-detail --provider api
```

- 新增 pytest：

```bash
RUN_LLM_CONTRACT_TESTS=1 LLM_CONTRACT_PROVIDER=local pytest -q tests/test_llm_fixture_contract.py
```

验证：

```bash
pytest -q
```

## 30. API link selector 选偏导致 Rakuten 父页没有进入 internship 详情页

现象：

- 网页产品流选择 API 模型、确认 Rakuten 官方工程师新卒页后，最近一次 run `37` 显示 `found_openings`，但保存的是错误的 `セキュリティコース`。
- Debug 里父页的 accepted links 是：
  - `/careers/engineer/`
  - `/careers/midcareer/`
  - `/careers/`
  - `/careers/graduates/`
- 真正的 internship detail links：
  - `/careers/graduates/event/natsunojin-2028joiners/`
  - `/careers/graduates/event/rakuten-tech-camp-2028joiners/`
  没有被 API selector 选中。
- 因为 `MAX_SECONDS_PER_COMPANY=90`，流程在错误分支上耗时后停止。

原因：

- `DecisionEngine.select_links()` 只要 LLM 返回非空结果，就直接信任 LLM，不再合并 deterministic high-signal links。
- NRI 专用的 `CourseIndexExtractor` 兜底条件过宽，误把 Rakuten 页面全站导航里的 `セキュリティ` 当成 NRI 风格 internship course，生成假 URL：

```text
https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/contents/internship/security/
```

当前修复：

- `select_links()` 改为合并：
  - LLM selected links
  - deterministic fallback high-signal links
- 相同 URL 取更高分，再整体按 score 排序，避免 API 模型漏掉页面上显著的 internship detail links。
- `CourseIndexExtractor` 只在 NRI 这类 cohort course index URL 上启用：

```text
/recruit/<year>/
/recruit/<year>/contents/internship/
```

- Rakuten `/careers/graduates/recruit_engineer/` 不再触发 course index fallback。

验证：

```bash
pytest -q
python -m app.cli crawl-source 16
python -m app.cli debug-run <latest-run-id>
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

## 31. Run 38 进入 Rakuten 详情页后仍未抽取岗位

现象：

- `run 38` 使用 Rakuten 官方工程师新卒页作为 source：

```text
https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/
```

- 系统实际已经访问到正确的 2028 internship/event 详情页：
  - `/careers/graduates/event/natsunojin-2028joiners/`
  - `/careers/graduates/event/rakuten-tech-camp-2028joiners/`
- 但最终结果仍是：

```text
recruiting_page_found_but_no_specific_openings
job_candidates = []
```

原因：

- 第一次 API link selection 超时：

```text
ReadTimeout: request timed out after 60.0s
```

- 旧逻辑把这次超时当成整轮 LLM 不可用，后续页面分类、链接选择、岗位抽取全部被禁用。
- 正确详情页被 fallback 规则分类为 `internship_program/select_next_links`，而 pipeline 旧逻辑只在 `job_detail/job_list/extract_jobs` 时抽取岗位，所以没有形成任何候选岗位。

当前修复：

- LLM transient failure 不再关闭整轮 agent：
  - timeout / 429 / 5xx 只让当前步骤 fallback
  - 后续页面仍继续尝试 LLM 分类和抽取
  - fatal config/auth/connection 问题才禁用本轮 LLM
- `internship_program` 页面如果已经有目标实习证据，也会尝试抽取岗位，同时继续探索子链接。
- 为避免重新引入 NRI 年度索引页泛化岗位，`/recruit/<year>/` 和 `/recruit/<year>/contents/internship/` 仍由 course index fallback 处理，不直接抽泛化标题。
- 后续 run 的 debug notes 会记录当前 decision model provider/model，避免再出现“网页选择了 API 但 run 里无法确认”的诊断盲点；不会记录 API key。

验证：

```bash
pytest -q
```

结果：

```text
64 passed, 2 skipped
```

## 32. Run 41 两个 accepted candidates 被压成一个 job，Role 链接跳到追踪申请页

现象：

- `run 41` 的 `crawl_job_candidates` 中有 2 个 accepted：
  - `夏の陣 短期インターンシップ`
  - `Rakuten TECH Camp 長期インターンシップ`
- 但 `crawl_runs.jobs_found = 1`，`jobs` 表只保留了 1 条。
- 网页 Jobs 表的 Role 标题链接跳到：

```text
https://ac.ebis.ne.jp/tr_set.php?...
```

而不是 Rakuten 官方岗位来源页。

原因：

- pipeline 和数据库都优先用 `apply_url` 做去重键。
- Rakuten 两个不同 internship 项目共用同一个 `ENTRY` / tracking / login 申请链接，因此被误判为同一条岗位。
- Jobs 页面 Role 链接优先使用 `apply_url`，所以标题跳到了追踪/申请跳转地址。

当前修复：

- 对明显通用的申请/追踪/登录 URL 不再只用 `apply_url` 去重，改用：

```text
generic-apply + company + title + location + source_url
```

- pipeline 内存去重和 SQLite `dedupe_key` 使用一致规则。
- Jobs 页面 Role 标题固定链接到 `source_url`；如果 `apply_url` 不同，则单独显示 `apply` 链接。

验证：

```bash
pytest -q
```

结果：

```text
67 passed, 2 skipped
```

## 33. 整体架构仍是 LLM-assisted workflow，缺少 PageDigest、自诊断和早期审计

现象：

- 页面直接以长文本和链接列表交给 LLM，缺少分块和去噪。
- 局部失败或预算耗尽时容易返回 `0 jobs`，无法区分业务完成还是技术性提前结束。
- frontier 主要靠链接关键词和 LLM 选择，不能稳定给真实实习详情页高分。
- verifier 只在岗位抽取后参与，浪费 token 和抓取预算。
- run outcome 过于二元，难以表达 need retry / manual review / technical incomplete。

原因：

- 主流程仍是线性 workflow：

```text
fetch → classify → select links → extract → verify → save
```

而不是以证据为中心的 agent loop。

当前修复：

- 新增 `PageDigest`：
  - 去噪 header/footer/nav/script/cookie/search/language
  - 按 section/card/li/table row 分块
  - 记录 high-signal blocks、candidate links/actions、open/closed signals、uncertainties
- 新增 `EvidenceScorer`，在访问链接和抽岗位前做早期审计。
- pipeline 改为 digest-first：

```text
fetch/render → digest → early audit → classify_digest → extract_jobs_from_digest → select_digest_links → verifier → outcome diagnosis
```

- frontier audit 记录 queued/rejected reason，run 页面展示 frontier events。
- 新增 retry trace 和更细 outcome：
  - `strong_no_opening`
  - `uncertain_need_retry`
  - `technical_incomplete`
  - `recruiting_page_found_need_detail_retry`
  - `manual_review_needed`
  - `blocked_or_login_required`
- Playwright 作为 `BROWSER_FALLBACK=auto` 的受控 render fallback，只点击高分非提交类控件。
- 新增 CLI：

```bash
python -m app.cli probe-digest URL
python -m app.cli replay-run RUN_ID
python -m app.cli seed-test-sources
```

验证：

```bash
pytest -q
```

结果：

```text
71 passed, 2 skipped
```

## 34. 当前 Codex 沙箱无法完成 live smoke，DNS 失败不能被误报为无岗位

现象：

- 在本次重构验证中执行：

```bash
BROWSER_FALLBACK=never MAX_RENDER_SECONDS=5 python -m app.cli probe-digest https://global.rakuten.com/corp/careers/graduates/recruit_engineer/
```

- 返回 `fetch_failed`，错误为：

```text
[Errno 8] nodename nor servname provided, or not known
```

结论：

- 这表示当前执行沙箱无法解析外部域名，不能用这次 live probe 判断 agent 是否找不到岗位。
- 系统应把这类结果归入 `technical_incomplete` / fetch failure evidence，而不是 `strong_no_opening`。

当前状态：

- `probe-digest` 已能输出空 digest 和 uncertainty：
  - `fetch status is fetch_failed`
  - `no high-signal content block extracted`
- live 5 公司验证需要在用户本机终端网络可用时运行。

## 35. 五个官方测试源 refresh 仍抓不到有效岗位

现象：

- Rakuten 页面被误判为 `login_required`，原因是页面导航或隐藏文案里出现 `login/sign in`，fetcher 就把整页当成登录页。
- Mercari 页面已经包含 `See open positions` 和 `employment_type=internships+new-graduate-hiring`，但 frontier 错误选择了 engineering tech stack。
- NRI 年度页已经把 IT / DX / Security 技术课程排进 frontier，但本地 LLM 链接选择/抽取调用耗尽 180 秒预算，实际只访问了 consulting。
- NRI consulting 被 verifier 接受为 SE，说明业务/咨询类课程没有在审计层被足够早地拒绝。

原因：

- `login_required` 检测过宽。
- noise 关键词里使用了裸字符串 `ir`，导致 `hiring` 这类正常招聘 URL 被误判为 IR/noise。
- frontier 分数没有区分技术课程和 consulting 课程，同分时按页面顺序先访问 consulting。
- digest 链接选择优先调用 LLM，本地模型慢或返回 schema 不完整时会浪费整轮预算。

当前修复：

- login 判断改为只在明确 `login required/authentication required` 或短登录页 URL 中触发。
- 外部 ATS 白名单加入 `workable.com` / `apply.workable.com`。
- 移除裸 `ir` noise，改为 `investor relations` / `/ir/`。
- link scorer 对 `open positions`、`employment_type=internships`、IT/DX/Security/Tech Camp/夏の陣加权，对 consulting/business-only 课程降权。
- `classify_digest` / `select_digest_links` / `extract_jobs_from_digest` 改成确定性高证据优先，证据不足才调用 LLM。
- verifier 新增 business/consulting program 拒绝。
- 已用 `audit-jobs --prune` 删除旧的 NRI consulting 脏岗位。

新增测试：

- Rakuten 页面有 login 导航时不再标成 login required。
- Mercari `See open positions` 排名高于 technology stack。
- NRI IT/DX/Security 排名高于 consulting。
- Rakuten 父页能从两个 program card 拆出 `夏の陣` 和 `Rakuten TECH Camp`。

验证：

```text
75 passed, 2 skipped
```

## 36. Retry 只是记录建议，没有真正驱动 agent 继续运行

现象：

- run6 从 `https://working.nri.co.jp/recruit/` 开始，只访问了一个泛招聘入口页。
- 页面中存在 `https://working.nri.co.jp/recruit/2028/`，link text 为 `2028年卒向け採用サイトをオープンしました。`
- LLM 返回 schema 不完整：
  - `JobOpening` 缺少 `company` / `source_url`
  - `SelectedLink` 缺少 `score`
- deterministic fallback 没有把 `/recruit/2028/` 加入 frontier。
- 系统返回 `uncertain_need_retry` 后结束，说明 retry 只是 outcome/trace，不是实际动作。

原因：

- 主循环只在现有 frontier 非空时运行。
- frontier 为空时没有进入 self-diagnosis 阶段。
- `RetryAttemptTrace` 只保存“应该 retry”，没有重新入队 URL。
- 泛招聘入口 `/recruit/` 会先尝试 LLM 抽岗位/选链接，容易被慢模型或坏 JSON 拖住。

当前修复：

- 新增 self-recovery frontier：
  - 从 raw page links、digest links、推断 cohort root 中重新挖候选 URL。
  - 对 `/recruit/2028/`、`/contents/internship/`、`2028年卒`、`新卒採用サイト`、`採用サイトをオープン` 等信号加权。
  - 对 people/culture、社長メッセージ、woman、パンフレット、FAQ、news/blog 等内容页降权。
- self-recovery 不是只写 trace，会实际 enqueue `CrawlCandidate` 并继续抓取。
- 当泛入口页没有明确 opening 证据时，跳过 LLM job extraction。
- 当页面存在高置信 recovery link 时，跳过 LLM link selection，直接让 self-recovery 接管。
- run trace 中记录：
  - `RetryAttemptTrace(action="enqueue_recovery_links")`
  - `FrontierEventTrace(event_type="self_recovery_queued")`
  - `self_recovery_enqueued` verifier note

新增测试：

- 从 NRI 泛入口 `https://working.nri.co.jp/recruit/` 开始，即使 LLM 不选链接、不抽岗位，也必须自动进入 `/recruit/2028/`。
- 进入 `/recruit/2028/` 后通过 course index fallback 抽出 IT / DX / Security 三个技术 internship，并拒绝 consulting。

验证：

```text
76 passed, 2 skipped
```
