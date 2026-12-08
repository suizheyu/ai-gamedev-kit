# UsageStats

统计本机 Claude Code 会话记录（`~/.claude/projects/**/*.jsonl`）里，主会话和子 agent 各用了哪个模型、多少 token，以及子 agent 单次运行的 token / 回合 / 耗时中位数。只读，只输出模型名和数字，不输出对话内容。

```bash
python -I tools/UsageStats/usage_stats.py
```

结论和怎么用这些数分活，见 [`docs/模型分工.md`](../../docs/模型分工.md)。
