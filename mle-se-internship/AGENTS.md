# Agent Instructions

在修改这个项目之前，先阅读：

1. `README.md`
2. `docs/conversation-context.md`
3. `bugs.md`

本项目的核心目标是构建一个日本 SE/MLE/Agent internship search agent，而不是靠公司特例堆规则的普通爬虫。

## Non-Negotiables

- 官网和主流 ATS/招聘站优先。
- 不把 blog、访谈、就活建议、历史页面、口コミ/review/salary 页面当作岗位。
- LLM 不直接控制浏览器 DOM；它只做结构化判断。
- 程序负责 frontier、URL 访问、去重、深度限制、入库和审计。
- 0 job 不是最终答案，必须先经过 run inspection 和 recovery planning，除非有强 no-opening 证据。
- 每个修复都要补测试。
- 每个复发风险都要写入 `bugs.md`。

## Product Direction

下一阶段应优先实现：

- `RunInspector`
- `RecoveryPlanner`
- 自动 recovery loop
- 更强的 debug/recovery UI

避免继续走“用户发现一个公司失败 -> 为该公司加一条规则”的路线。必要的规则可以作为 verifier guardrail，但不应该成为主要智能来源。
