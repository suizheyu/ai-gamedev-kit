# StudioLock：多 agent 共用 Roblox Studio 时的 Play / Edit 协调

几条 agent 线同时开着时，经常出现这些情况：A 在 Edit 里改节点，B 开了 Play；B 在跑测，C 把 Play 停了；有人往别人的测试里发键盘输入。StudioLock 给每个 Studio 实例（按 `studio_id` 区分）记一份占用状态，在调用 Studio 工具之前先判断能不能做。

## 规则

| 动作 | 什么时候放行 | 什么时候拦下 |
|------|--------------|--------------|
| 开 Play `start_stop_play(true)` | Play 空着、没有别人的活跃 Edit 租约（租约主人自己也在排队等 Play 的不算）、队首是自己或队列为空。放行后自动拿 Play 锁 | 拦下时自动进等 Play 的队列 |
| 停 Play `start_stop_play(false)` | 锁在自己手里（停完自动释放） | 别人的 Play；没人登记的 Play（可能是用户手动开的），要先问清楚再 `takeover` |
| 键鼠 / 走路 `user_*_input`、`character_navigation` | 自己的 Play，或没人登记 | 别人的 Play |
| Edit 写 `execute_luau(Edit)`、`multi_edit`、`insert_asset`、`generate_*` | 没有别人的 Play。每次调用续一份 3 分钟的 Edit 租约；有人排队等 Play 时会提示你收尾 | 别人正在 Play |
| 只读：`execute_luau(Client/Server)`、`search_game_tree`、`inspect_instance`、`script_read`、截图等 | 一律放行。查别人的 Play 时会提示只能只读 | — |

- 失效时间：Play 锁 15 分钟内没有任何 Studio 调用就失效（可以用 `hold` 延长）；Edit 租约 3 分钟；排队项 2 分钟不刷新就移出队列。
- 每轮结束（Stop 钩子）释放自己的 Edit 租约；会话结束（SessionEnd）释放自己名下所有的锁。Play 锁不会在轮次结束时自动释放，所以**测完要自己停 Play**。
- 身份：桌面端用 `CLAUDE_CODE_HOST_SESSION_ID`（侧栏的 `local_…` id，可以直接拿来 SendMessage），没有时用 `CLAUDE_CODE_SESSION_ID`，Devin 和 Cursor 用 `--owner 名字`。
  - Devin 也会跑钩子，钩子按会话名（如 `selective-trip`）认人；CLI 不带 `--owner` 会退回 Windows 用户名，几条线共用一个身份、和钩子对不上，轮到时开 Play 仍被拒、队首一直卡着别人。**被拒提示里的 `wait` 命令已带好 `--owner`，原样复制**。
  - 2026-12-01 起 CLI 有会话 id 环境变量时一律用会话 id，忽略手填的 `--owner`（会提示一句），线名只用 `note` 写；`test add` / `note` 只接一段内容，以 `-` 开头的参数（`--help`、`--studio`）不再被登记成内容。
- Play 里 `execute_luau(Client/Server)` require `UtilsSystem` / `NetWork` 时，钩子会提醒「拿到的是没 Init 的副本」，并指向调试桥；`StudioMcpCli` 命令行也有同样提醒。
- 开 Play 前的 Edit 只读核对（如 `GetEditorSource`）也会记 Edit 租约；只要你已在等 Play 的队列里，这份租约就不挡别人开 Play，不会互相卡死。
- 状态文件放在 `%LOCALAPPDATA%\StudioLock\`，出错日志是 `hook-error.log`。钩子出错时一律放行，不会卡住 agent。

## 统一跑测（待测清单）

每次开 Play 都要编译、进服、走到测试点，成本很高，所以一局要测完尽可能多的点：

- 一个任务的多个问题先全部改完，写成一张清单（步骤 + 看什么算通过），开**一局** Play 按清单测完，不要改一处测一次。
- 子 agent 不开 Play：实现型子 agent 在回报里列出「需要实测的点」，由主 agent 合进同一局测；验收子 agent 只做静态审查。
- 跨线：`test add "步骤 + 通过标准"` 登记待测项。谁拿到 Play，钩子（或 `wait` 的输出）就把别人的待测项列给他，在同一局里顺手测掉，测完 `test done <编号> "结果 + 截图"`，再 SendMessage 告诉登记人。`test list` 查看清单和 24 小时内的结果。

## 安装（Claude Code）

双击 `安装钩子.bat`，或者运行 `python install_hooks.py`。它会把 PreToolUse / PostToolUse / Stop / SessionEnd 四个钩子幂等地合并进 `~/.claude/settings.json`。卸载用 `python install_hooks.py --remove`。**新开的会话才生效**，已经在跑的会话要重开，或者先手动用 CLI。

## CLI（没装钩子的会话、Devin、Cursor 手动用）

```bash
python "tools/StudioLock/studio_lock.py" status
python "tools/StudioLock/studio_lock.py" note "测怪物 UI"
python "tools/StudioLock/studio_lock.py" wait play --studio 开发人员 --timeout 900
python "tools/StudioLock/studio_lock.py" acquire play --studio 开发人员 --owner Devin-xx
python "tools/StudioLock/studio_lock.py" hold play --studio 开发人员 --minutes 20
python "tools/StudioLock/studio_lock.py" release
python "tools/StudioLock/studio_lock.py" takeover play --studio 开发人员
python "tools/StudioLock/studio_lock.py" test add "进第 1 关落水，看怪物头顶「!」弹一次"
python "tools/StudioLock/studio_lock.py" test list
python "tools/StudioLock/studio_lock.py" test done 3 "通过，截图 docs/xx.jpg"
```

`--studio` 可以写完整 `studio_id`、id 前缀（如 `d86e76d6`），或 `list_roblox_studios` 里名字的一部分（名字里带 placeId，写 placeId 也行）。本地记录（钩子记下的 `names.json`、已有状态文件）匹配不到唯一时，会通过 `tools/StudioMcpCli` 直接问一次 MCP 的 `list_roblox_studios` 再匹配，所以命令行 MCP 不走钩子也能用片段；匹配到多个会列出候选。
