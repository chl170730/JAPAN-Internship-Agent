# Japan Internship Frontier Agent

这是一个从零重写的本地工具，用于查找日本开放中的 `SE / MLE / Agent 开发` internship。

核心原则：

- LLM 不直接点网页、不猜 selector、不控制 DOM。
- 程序负责搜索、抓取、URL 队列、去重、深度限制和入库。
- LLM 只在受控 JSON schema 内做四件事：生成搜索 query、排序候选 URL、选择下一批链接、分类/抽取页面。
- 搜索 query 默认使用日文招聘语境：`採用 / 新卒 / インターンシップ / エンジニア / 技術職 / 2028卒`，避免英文 `careers internship` 带来大量无关英文站点。
- 独立的 Evidence Verifier 会在入库前校验“日本 + 实习 + SE/MLE/Agent + 非关闭”证据。
- 每次运行都会保存 Debug Report：访问了哪些页面、为什么选择/跳过链接、候选岗位为什么被接受/拒绝。
- “没找到岗位”是合法业务结果，会返回 `no_openings_found`、`recruiting_page_found_but_no_specific_openings` 或 `unknown`，不是报错。

## Architecture

```text
Frontend
  -> URL Resolver
     -> LLM query generation
     -> Search API
     -> LLM candidate ranking
  -> User URL Confirmation
  -> Crawl Orchestrator
     -> priority frontier queue
     -> httpx fetcher, Playwright fallback if installed
     -> link extraction
     -> LLM link selection
     -> page classification
     -> job extraction
     -> evidence verifier
     -> debug reporter
  -> SQLite
  -> Frontend / report
```

## Project Context

这个项目的关键上下文已经整理在：

- `docs/conversation-context.md`
- `bugs.md`
- `AGENTS.md`

后续开发不要只按单个公司补规则。当前产品方向是加入 `RunInspector`、`RecoveryPlanner` 和自动 recovery loop，让 agent 在 0 job 或抽取失败时自己诊断并二次行动。

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,browser]"
python -m playwright install chromium
```

Local model default:

```bash
export LOCAL_LLM_OPENAI_BASE_URL=http://127.0.0.1:11434/v1
export LOCAL_LLM_MODEL=qwen2.5:7b-instruct
```

Optional API model for capability probes:

```bash
export API_LLM_BASE_URL=https://api.openai.com/v1
export API_LLM_MODEL=your-api-model
export API_LLM_API_KEY=...
```

Use this to compare local vs API model behavior on the same fetched page:

```bash
python -m app.cli llm-probe-url "https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/" --company Rakuten --provider both
```

If the API model selects internship detail links but the local model does not, the base model is likely part of the problem. If neither model sees the relevant links and `link_count` is low, inspect fetching/link extraction instead.

Search provider options:

```bash
# No-key fallback. Good for local testing, less stable than paid APIs.
export SEARCH_PROVIDER=ddg_html

# Recommended stable API option.
export SEARCH_PROVIDER=brave
export BRAVE_SEARCH_API_KEY=...
```

Also supported: `bing`, `serpapi`, `tavily`.

## Commands

```bash
python -m app.cli init-db
python -m app.cli status
python -m app.cli resolve "NRI"
python -m app.cli confirm SESSION_ID CANDIDATE_INDEX
python -m app.cli crawl-source SOURCE_ID
python -m app.cli llm-probe-url URL --company COMPANY --provider both
python -m app.cli collect
python -m app.cli runs
python -m app.cli debug-run RUN_ID
python -m app.cli audit-jobs
python -m app.cli audit-jobs --prune
python -m app.cli report
python -m app.cli serve --port 8013
```

Web flow:

1. Open `http://127.0.0.1:8013/companies`
2. Input a company name.
3. Confirm one official/company/ATS candidate URL.
4. The crawler checks a bounded frontier and writes evidence-backed jobs to SQLite.
5. Open `/jobs` for verified positions.
6. Open a run from `/companies#runs` when you need to debug why a company produced no jobs.

## Important Config

```bash
export MAX_DEPTH=2
export MAX_PAGES_PER_COMPANY=15
export MAX_LINKS_PER_PAGE=15
export MIN_LINK_SCORE=0.35
export LLM_REQUIRED=0
```

`LLM_REQUIRED=0` means the system uses deterministic fallbacks if the local model is unavailable. Set `LLM_REQUIRED=1` when you want to strictly test the LLM decision path.
