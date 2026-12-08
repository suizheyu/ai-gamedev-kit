# ai-gamedev-kit

**一个人用 AI Agent 做游戏的研发体系**：一份规则同时驱动 Claude Code / Cursor / Devin，多 Agent 分工（总控、编写、验收），把 AI 反复犯的错做成钩子拦住，以及用命令行让 Agent 自己开 Roblox Studio 跑测。

这套东西在真实项目里跑过：多款上线 Roblox 游戏的日常开发，以及一款由一个人加多 Agent、12 天从立项到上线的独立游戏。

> 这是个人研发体系的公开整理版，规则原文是中文。不含任何公司项目代码；文中出现的「项目 H / 项目 T」是匿名代号。

## 解决什么问题

用 AI 写游戏，真正耗时的往往不是写代码，而是这些：

- AI 改完说「完成了」，其实没进游戏验证，或者验证的是旧代码；
- 修 bug 只在症状上打补丁，同一根因在别处还在；
- 同一个错反复犯，写进规则也挡不住；
- 多个 AI 工具、多条 Agent 线并行，规则各读各的、Studio 互相抢。

## 核心思路

**1. 规则单源**
[`AGENTS.md`](AGENTS.md) 是唯一源头，[`tools/RulesSync`](tools/RulesSync/) 把它同步到三个 AI 工具各自读的位置，改一处、处处生效。每条规则后面的括号写着「当时犯了什么错」，让 AI 读到具体场景，而不是空洞的要求。

**2. 多 Agent 分工**
主 Agent 负责拆任务和整体验证，实现交给并行的子 Agent，最后由独立的验收 Agent（[`agents/sonnet-reviewer.md`](agents/sonnet-reviewer.md)）做静态审查。验收 Agent 要逐条写出「现象 → 根因 → 这次改的是哪一层」，判断是根因修复还是打补丁。画面类工作另有美术把关 Agent（[`agents/art-director.md`](agents/art-director.md)），每一版都新开，不续接上一轮，避免顺着主 Agent 的思路打勾。

**3. 踩坑变工具**
累计 1595 条踩坑记录（去重 922 条）。统计下来的结论是：**只写进文档的坑会复发，落进工具的坑不再出现。** 所以能写成检查的一律做成钩子，只有需要判断的才写成文字规则。详见 [`docs/方法论-踩坑变工具.md`](docs/方法论-踩坑变工具.md)。

**4. 按难度分配模型**
只按两件事分活：做错了代价多大、结果能不能用机器核对。拍板、找根因、验收审查给强模型；按清单替换、跑脚本收结果给轻量模型；中档模型在我 7 周的记录里并不省（子 Agent 单次 token 中位数 158 万，强模型 72 万），不再派活。子 Agent 不开 Play、不提交，Play 实测由主 Agent 汇总后统一跑一局。分工表和数据见 [`docs/模型分工.md`](docs/模型分工.md)。

## 目录

| 路径 | 是什么 |
|---|---|
| [`AGENTS.md`](AGENTS.md) | 规则源头：何时停下和人对齐、交付前硬约束（每条带当时犯的错）、多问题并行、验收与提交流程 |
| [`agents/`](agents/) | 验收 Agent、美术把关 Agent 的定义（Claude Code / Devin 通用格式） |
| [`tools/RulesSync/`](tools/RulesSync/) | 规则同步到 Claude Code / Cursor / Devin；Claude Code 钩子和 skill 链接的安装 |
| [`tools/HeredocGuard/`](tools/HeredocGuard/) | 钩子：拦截 AI 用 heredoc 内联长脚本（两层转义写坏文件还显示成功） |
| [`tools/StudioLaunchGuard/`](tools/StudioLaunchGuard/) | 钩子：拦截 AI 唤起 Roblox Studio（Windows 上会关掉所有 Studio 重启） |
| [`tools/StudioLock/`](tools/StudioLock/) | 多条 Agent 线共用一个 Studio：Play / Edit 占用锁、排队、待测清单 |
| [`tools/StudioMcpCli/`](tools/StudioMcpCli/) | 命令行直连 Roblox Studio MCP：执行 Luau、开停 Play、模拟输入。完整的可运行示例（一条命令跑测 + 报告 + 演示动图）见 [roblox-agent-playtest](https://github.com/suizheyu/roblox-agent-playtest) |
| [`tools/UsageStats/`](tools/UsageStats/) | 统计本机 Claude Code 会话里主会话 / 子 Agent 各用了哪个模型、多少 token |
| [`rules/`](rules/) | 通用编码与协作习惯（Cursor `.mdc` 格式） |
| [`skills/perf-hotpath-review/`](skills/perf-hotpath-review/) | 热路径性能审查方法：规模门禁、链路、通病 / 通法 / 专项、分批落地 |
| [`docs/`](docs/) | 方法论与统计数据 |

## 快速开始

环境：Windows、Python 3.12+、Claude Code（Cursor / Devin 可选）。

```powershell
# 1. 查看钩子和 skill 链接的状态（不改任何东西）
python tools/RulesSync/install_claude.py

# 2. 安装 Claude Code 钩子（HeredocGuard、StudioLaunchGuard）和 skill 目录链接
python tools/RulesSync/install_claude.py --hooks --skills

# 3. 把 AGENTS.md 和 agents/ 同步到三个 AI 工具
powershell -NoProfile -File tools/RulesSync/sync-rules.ps1

# 4.（可选）多条 Agent 线共用 Studio 时装 StudioLock 钩子
python tools/StudioLock/install_hooks.py
```

各工具的用法见各自目录下的 README。

## 想直接看「踩坑 → 规则」的样子

读 [`AGENTS.md`](AGENTS.md) 的「交付前硬约束」一节：每一条都是一次真实返工之后补上的，括号里写着日期和当时的错。

## 许可证

[MIT](LICENSE)
