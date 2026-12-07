# HeredocGuard

Claude Code 的 PreToolUse 钩子：Bash / PowerShell 命令里用 heredoc（`<<'EOF'`）或 here-string（`@' '@`）内联一段超过 8 行的脚本，并且喂给解释器（python、node、bash、luau 等）或写进文件时，拦下这条命令，提示改用 Write 工具写成文件再运行。heredoc 没有结束行的也拦。

为什么：内联脚本要过 shell 和解释器两层转义，写坏时 Bash 只报 `unexpected EOF`，补丁根本没执行，后面的检查照样通过，看起来像成功了。2026-11-16 到 11-19 犯了 7 次，规则写了也没挡住，所以改成钩子。

放行：`git`、`gh` 开头的命令（提交说明、PR 正文），以及不喂解释器、不写文件的 heredoc。

## 安装 / 卸载

- 双击 `安装钩子.bat`，或 `python install_hooks.py`；卸载加 `--remove`。
- 写进 `~/.claude/settings.json` 的 `hooks.PreToolUse`，幂等，不动其它配置。新开的会话生效。

## 自测

`python heredoc_guard.py --test` 跑自带的正反例。改了判断逻辑先跑一遍。

## 被拦了怎么办

按提示把脚本用 Write 写进 scratchpad，再 `python 文件.py || exit 1`。不要为绕过钩子把脚本拆成多段 heredoc。
