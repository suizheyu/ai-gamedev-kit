# -*- coding: utf-8 -*-
"""
StudioLock：多个 agent 共用同一个 Roblox Studio 时，协调 Play / Edit 的占用，避免互相打断。

规则（每个 Studio 实例按 studio_id 各一份状态）：
- Play 独占：start_stop_play(is_start=true) 时自动拿 Play 锁；锁在别人手里时不能开、不能停、不能往里发键鼠。
- Edit 共享租约：Edit 数据模型里的写操作（execute_luau Edit、multi_edit、insert_asset 等）自动续一份租约；
  有别人的活跃 Edit 租约时不能开 Play（开 Play 会打断对方）。轮次结束（Stop 钩子）自动释放自己的 Edit 租约。
- 排队：开 Play 被拒的人自动进队列；锁空出来时只有队首能拿到。有人排队等 Play 时，正在 Edit 的人会收到「请尽快收尾」提示。
- 失效：Play 锁 15 分钟没有任何 Studio 调用就算失效（hold 可延长）；Edit 租约 3 分钟；队列项 2 分钟不刷新就丢。
- 会话结束（SessionEnd 钩子）释放这个会话名下所有锁。

身份：环境变量 CLAUDE_CODE_HOST_SESSION_ID（桌面端 local_… 会话 id）> CLAUDE_CODE_SESSION_ID > 钩子输入的 session_id；
只有这些都没有（Devin、Cursor）时才用 --owner，有会话 id 时 CLI 忽略 --owner。

用法：
  钩子（~/.claude/settings.json）：python studio_lock.py hook   （PreToolUse / PostToolUse / Stop / SessionEnd 都走这里）
  CLI：
    python studio_lock.py status
    python studio_lock.py wait play --studio <id或名字片段> [--timeout 900]   等到轮到自己能开 Play（不自己开）
    python studio_lock.py acquire play|edit --studio ... [--minutes N] [--note 说明]  手动拿锁（没有钩子的软件用）
    python studio_lock.py hold play|edit --studio ... --minutes N             延长自己的锁（比如 Play 里等用户看）
    python studio_lock.py release [play|edit|all] [--studio ...]              释放自己的锁
    python studio_lock.py note "在测怪物 UI"                                   给自己挂个说明，别人被拒时能看到
    python studio_lock.py takeover play --studio ...                          接管没人登记 / 已失效的 Play（先确认没人在用）
    python studio_lock.py test add "进第 1 关落水，看头顶「!」弹一次"           登记待测项（统一跑测：谁拿到 Play 谁一起测）
    python studio_lock.py test list | done <编号> "结果" | skip <编号> "原因"
"""
import json
import os
import re
import sys
import time

STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "StudioLock")
PLAY_STALE = 15 * 60
EDIT_LEASE = 3 * 60
QUEUE_STALE = 2 * 60
SEEN_KEEP = 30 * 60
SCRIPT = os.path.abspath(__file__).replace("\\", "/")

PREFIX = "mcp__Roblox_Studio__"
EDIT_TOOLS = {
    "multi_edit", "insert_asset", "generate_scene", "generate_procedural_model", "generate_mesh",
    "generate_material", "generate_texture", "generate_avatar", "auto_setup_avatar", "segment_mesh",
}
PLAY_INPUT_TOOLS = {"user_keyboard_input", "user_mouse_input", "character_navigation"}


# ---------------------------------------------------------------- 状态读写
def _now():
    return time.time()


def _lock_dir():
    os.makedirs(STATE_DIR, exist_ok=True)
    return os.path.join(STATE_DIR, ".mutex")


class _Mutex:
    """mkdir 是原子的，用它做跨进程互斥；5 秒拿不到就认为上一个持有者崩了，强拆。"""

    def __enter__(self):
        path = _lock_dir()
        start = _now()
        while True:
            try:
                os.mkdir(path)
                return self
            except FileExistsError:
                if _now() - start > 5:
                    try:
                        os.rmdir(path)
                    except OSError:
                        pass
                    start = _now()
                time.sleep(0.03)

    def __exit__(self, *a):
        try:
            os.rmdir(_lock_dir())
        except OSError:
            pass


def _state_path(studio):
    safe = "".join(c for c in studio if c.isalnum() or c in "-_") or "default"
    return os.path.join(STATE_DIR, safe + ".json")


def _load(studio):
    try:
        with open(_state_path(studio), "r", encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault("studio", studio)
    st.setdefault("play", None)
    st.setdefault("edit", {})
    st.setdefault("queue", [])
    st.setdefault("seen", {})
    return st


def _save(st):
    path = _state_path(st["studio"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _names():
    try:
        with open(os.path.join(STATE_DIR, "names.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _notes():
    try:
        with open(os.path.join(STATE_DIR, "notes.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _all_studios():
    if not os.path.isdir(STATE_DIR):
        return []
    # 只认 studio_id 命名的状态文件；names / notes / tests 等辅助文件不是 Studio 状态
    return [f[:-5] for f in os.listdir(STATE_DIR) if f.endswith(".json") and len(f) == 41]


def _prune(st):
    now = _now()
    play = st["play"]
    if play and now - max(play.get("last", 0), play.get("until", 0) - PLAY_STALE) > PLAY_STALE:
        st["play"] = None
    for owner, lease in list(st["edit"].items()):
        if now > max(lease.get("last", 0) + EDIT_LEASE, lease.get("until", 0)):
            del st["edit"][owner]
    st["queue"] = [q for q in st["queue"] if now - q.get("ts", 0) <= QUEUE_STALE]
    st["seen"] = {k: v for k, v in st["seen"].items() if now - v <= SEEN_KEEP}


def _who(owner):
    note = _notes().get(owner)
    return f"{owner}（{note}）" if note else owner


def _ago(ts):
    return f"{int(_now() - ts)} 秒前"


# ---------------------------------------------------------------- 判定
def _play_blocker(st, me):
    """开 Play 的阻碍：返回说明文字；没有阻碍返回 None。"""
    play = st["play"]
    if play and play["owner"] != me:
        return (f"Studio 正在被 {_who(play['owner'])} 用于 Play（{_ago(play['since'])}开始，最后活动 {_ago(play['last'])}）。"
                f"不要停别人的 Play。")
    # 自己也在排队等 Play 的人，Edit 已经收尾（开 Play 前的只读核对也会记一份租约），不算阻碍；
    # 否则几条线核对完互相挡住开 Play，谁都进不去
    queued = {q["owner"] for q in st["queue"] if q["want"] == "play"}
    others = {o: l for o, l in st["edit"].items() if o != me and o not in queued}
    if others:
        lines = "；".join(f"{_who(o)} 最后改动 {_ago(l['last'])}" for o, l in others.items())
        return f"有人正在 Edit 里改东西，现在开 Play 会打断它：{lines}。"
    head = next((q for q in st["queue"] if q["want"] == "play"), None)
    if head and head["owner"] != me:
        return f"{_who(head['owner'])} 排在你前面等 Play。"
    return None


def _enqueue(st, me, want="play"):
    for q in st["queue"]:
        if q["owner"] == me and q["want"] == want:
            q["ts"] = _now()
            return
    st["queue"].append({"owner": me, "want": want, "ts": _now(), "since": _now()})


def _dequeue(st, me, want="play"):
    st["queue"] = [q for q in st["queue"] if not (q["owner"] == me and q["want"] == want)]


def _wait_hint(studio, me=None):
    # 带上钩子认的身份：没有会话 id 环境变量的软件（Devin、Cursor）CLI 默认退回 Windows 用户名，
    # 排进队的是另一个身份，轮到它时钩子不认，队首一直卡着所有人
    owner = f" --owner {me}" if me else ""
    return (f"等它空出来：后台跑 `python \"{SCRIPT}\" wait play --studio {studio}{owner}`（轮到你时退出码 0），"
            f"或用 Monitor 等这条命令结束；也可以 ListAgents 找到对方后 SendMessage 问它多久用完。"
            f"不要反复重试 start_stop_play。状态总览：`python \"{SCRIPT}\" status`。")


# ---------------------------------------------------------------- 待测清单（统一跑测）
def _tests_path():
    return os.path.join(STATE_DIR, "tests.json")


def _load_tests():
    try:
        with open(_tests_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save_tests(tests):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = _tests_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tests, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _tests_path())


def _tests_brief(me):
    """拿到 Play 时列出别人登记的待测项，让这一局顺手测掉，省一次开 Play。"""
    pending = [t for t in _load_tests() if t.get("status") == "pending" and t["owner"] != me]
    if not pending:
        return ""
    lines = "\n".join(f"  #{t['id']} [{_who(t['owner'])}] {t['desc']}" for t in pending[:10])
    return (f"\n[StudioLock] 统一跑测：别的线登记了 {len(pending)} 条待测项，请在这一局里一起测（只测，不改它们的代码）；"
            f"每测完一条执行 `python \"{SCRIPT}\" test done <编号> \"结果 + 截图路径或日志\"`，"
            f"测不了就 `test skip <编号> \"原因\"`：\n{lines}")


def cmd_test(args):
    sub = args[0] if args else "list"
    me = _cli_owner(args)
    with _Mutex():
        tests = _load_tests()
        if sub == "add":
            words = _positional(args[1:])
            # 2026-11-08 / 11-18：`test add --help`、`test add --studio x "…"` 把选项登记成了待测内容
            bad = [w for w in words if w.startswith("-")]
            if bad or len(words) != 1 or not words[0].strip():
                sys.exit("用法：test add \"步骤 + 看什么算通过\"（只接一段内容，不认 " + (", ".join(bad) or "其它参数") +
                         "；内容里有空格要整段加引号）。没有登记。")
            desc = words[0].strip()
            tid = max([t["id"] for t in tests] or [0]) + 1
            tests.append({"id": tid, "owner": me, "desc": desc, "status": "pending", "ts": _now()})
            _save_tests(tests)
            print(f"已登记待测 #{tid}。下一个拿到 Play 的人会一起测；结果用 `test list` 查看。")
            return 0
        if sub in ("done", "skip", "cancel"):
            tid = int(args[1])
            note = args[2] if len(args) > 2 else ""
            for t in tests:
                if t["id"] == tid:
                    t["status"] = {"done": "done", "skip": "skipped", "cancel": "cancelled"}[sub]
                    t["result"] = note
                    t["by"] = me
                    t["done_ts"] = _now()
            _save_tests(tests)
            print(f"#{tid} 已标记 {sub}。记得 SendMessage 告诉登记人。")
            return 0
        # list：默认只显示没处理的和 24 小时内的结果
        now = _now()
        shown = [t for t in tests if t["status"] == "pending" or now - t.get("done_ts", now) < 86400]
        if not shown:
            print("没有待测项。")
        for t in shown:
            res = f" → {t['status']}（{_who(t.get('by', '?'))}）：{t.get('result', '')}" if t["status"] != "pending" else ""
            print(f"#{t['id']} [{_who(t['owner'])}] {t['desc']}{res}")
    return 0


# ---------------------------------------------------------------- 钩子
def _hook_owner(data):
    return os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or data.get("session_id") or "unknown"


def _out(decision=None, reason=None, context=None, event="PreToolUse"):
    spec = {"hookEventName": event}
    if decision:
        spec["permissionDecision"] = decision
        if reason:
            spec["permissionDecisionReason"] = reason
    if context:
        spec["additionalContext"] = context
    print(json.dumps({"hookSpecificOutput": spec}, ensure_ascii=False))


def _pre_tool(data):
    tool = data.get("tool_name", "")
    if not tool.startswith(PREFIX):
        return
    name = tool[len(PREFIX):]
    inp = data.get("tool_input") or {}
    studio = inp.get("studio_id")
    if not studio:
        return
    me = _hook_owner(data)
    now = _now()
    with _Mutex():
        st = _load(studio)
        _prune(st)
        st["seen"][me] = now
        play = st["play"]
        mine_play = bool(play and play["owner"] == me)
        if mine_play:
            play["last"] = now
        other_play = bool(play and not mine_play)
        decision, reason, context = None, None, None

        if name == "start_stop_play":
            if inp.get("is_start"):
                blocker = _play_blocker(st, me)
                if blocker:
                    _enqueue(st, me)
                    decision, reason = "deny", f"[StudioLock] {blocker}你已进入等 Play 的队列。{_wait_hint(studio, me)}"
                else:
                    _dequeue(st, me)
                    st["edit"].pop(me, None)
                    st["play"] = {"owner": me, "since": now, "last": now}
                    context = (f"[StudioLock] 你拿到了这个 Studio 的 Play 锁。这一局把你所有待测的点一次测完，测完立刻 start_stop_play(false) 释放；"
                               f"需要 Play 里等用户看超过 15 分钟，先 `python \"{SCRIPT}\" hold play --studio {studio} --minutes N`。"
                               + _tests_brief(me))
            else:
                if other_play:
                    decision, reason = "deny", (f"[StudioLock] 这个 Play 是 {_who(play['owner'])} 开的（最后活动 {_ago(play['last'])}），"
                                                f"不要停别人的 Play。需要 Edit 就排队：{_wait_hint(studio, me)}")
                elif not play:
                    decision, reason = "deny", (f"[StudioLock] 这个 Play 没有人登记（可能是用户手动开的，或还没加载钩子的老会话开的）。"
                                                f"先问清楚是谁在用：ListAgents 后 SendMessage 问各条线，或问用户；"
                                                f"确认没人在用后再 `python \"{SCRIPT}\" takeover play --studio {studio}`，然后重试。")
                else:
                    st["play"] = None
                    context = "[StudioLock] 已释放 Play 锁。" + (
                        f"队首 {_who(st['queue'][0]['owner'])} 在等 Play，可以 SendMessage 告诉它。" if st["queue"] else "")
        elif name in PLAY_INPUT_TOOLS:
            if other_play:
                decision, reason = "deny", f"[StudioLock] 这个 Play 是 {_who(play['owner'])} 开的，不要往别人的测试里发输入。{_wait_hint(studio, me)}"
        else:
            is_edit = name in EDIT_TOOLS or (name == "execute_luau" and inp.get("datamodel_type") == "Edit")
            if is_edit:
                if other_play:
                    decision, reason = "deny", (f"[StudioLock] Studio 正被 {_who(play['owner'])} 用于 Play，Edit 数据模型此时不可用，"
                                                f"也别停它的 Play。{_wait_hint(studio, me)}")
                else:
                    lease = st["edit"].setdefault(me, {"since": now})
                    lease["last"] = now
                    waiting = [q for q in st["queue"] if q["owner"] != me and q["want"] == "play"]
                    if waiting:
                        context = (f"[StudioLock] {_who(waiting[0]['owner'])} 在排队等 Play（{_ago(waiting[0]['since'])}开始等）。"
                                   f"请尽快收尾这批 Edit 改动，做完运行 `python \"{SCRIPT}\" release edit --studio {studio}` 让出 Studio。")
            elif other_play and name == "execute_luau":
                context = f"[StudioLock] 这是 {_who(play['owner'])} 的 Play，只能只读查询，不要改它的运行状态。"
        # 踩坑记录 2026-11-05/06/23、11-25：Play 里 require 框架模块拿到的是没 Init 的副本，
        # 读到的状态是空的；require UtilsSystem / NetWork 还会多一个收包分发器，刷「未注册 ClientRemoteEvent」污染报错统计
        if name == "execute_luau" and inp.get("datamodel_type") in ("Client", "Server") and decision != "deny":
            code = str(inp.get("code") or "")
            if "require(" in code and any(k in code for k in ("UtilsSystem", "NetWork", "AllSideCode")):
                warn = ("[StudioLock] 提醒：Play 里 execute_luau require 到的是模块新副本（没 Init、状态为空），"
                        "读到的状态不可信；require UtilsSystem / NetWork 还会刷「未注册 ClientRemoteEvent」报错，"
                        "统计报错前先滤掉或重开一局。要读真实状态用工程的调试桥（`TestService.DebugBridgeServer / DebugBridgeClient`，见框架说明「检查工具」）或临时 Script 探针。")
                context = (context + " " + warn) if context else warn
        _save(st)
    if decision or context:
        _out(decision, reason, context)


def _post_tool(data):
    tool = data.get("tool_name", "")
    if tool != PREFIX + "list_roblox_studios":
        return
    resp = data.get("tool_response")
    # 返回结构各版本不一（字符串 / content 数组 / 转义 JSON），直接正则抓 id + name
    text = resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)
    names = _names()
    for m in re.finditer(r'\\?"id\\?"\s*:\s*\\?"([0-9a-f-]{36})\\?"\s*,\s*\\?"name\\?"\s*:\s*\\?"(.*?)\\?"', text):
        names[m.group(1)] = m.group(2).strip()
    _save_names(names)


def _release(me, what="all", studios=None):
    out = []
    with _Mutex():
        for sid in studios or _all_studios():
            st = _load(sid)
            changed = False
            if what in ("edit", "all") and me in st["edit"]:
                del st["edit"][me]
                changed = True
                out.append(f"{sid}: 释放 Edit 租约")
            if what in ("play", "all") and st["play"] and st["play"]["owner"] == me:
                st["play"] = None
                changed = True
                out.append(f"{sid}: 释放 Play 锁（注意 Studio 本身是否还在 Play）")
            if what == "all":
                before = len(st["queue"])
                st["queue"] = [q for q in st["queue"] if q["owner"] != me]
                changed = changed or before != len(st["queue"])
            if changed:
                _save(st)
    return out


def hook():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return
    event = data.get("hook_event_name", "")
    try:
        if event == "PreToolUse":
            _pre_tool(data)
        elif event == "PostToolUse":
            _post_tool(data)
        elif event in ("Stop", "SubagentStop"):
            if event == "Stop":
                _release(_hook_owner(data), "edit")
        elif event == "SessionEnd":
            _release(_hook_owner(data), "all")
    except Exception as e:  # 钩子出错不能卡住 agent，放行并记日志
        with open(os.path.join(STATE_DIR, "hook-error.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {event} {e!r}\n")


# ---------------------------------------------------------------- CLI
OPTS_WITH_VALUE = ("--owner", "--studio", "--timeout", "--minutes")


def _positional(args):
    """去掉 --xxx 值 这类选项后剩下的位置参数（test add 的内容、note 的说明）。"""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in OPTS_WITH_VALUE:
            skip = True
        else:
            out.append(a)
    return out


def _cli_owner(args):
    # 身份和钩子统一：Claude Code 里有会话 id 就一律用它（钩子按它认人），--owner 只给没有会话 id 的 Devin / Cursor 用。
    # 2026-11-15：手填 --owner 线名，和钩子的 local_ id 对不上，自己的 Play 被当成别人的拦下。
    session = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or os.environ.get("CLAUDE_CODE_SESSION_ID")
    given = args[args.index("--owner") + 1] if "--owner" in args and args.index("--owner") + 1 < len(args) else None
    if session:
        if given and given != session:
            print(f"[StudioLock] 本会话身份是 {session}，忽略 --owner {given}（线名请用 note 写）。", file=sys.stderr)
        return session
    return given or os.environ.get("USERNAME", "me")




def _opt(args, key, default=None):
    if key in args:
        return args[args.index(key) + 1]
    return default


MCP_CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "StudioMcpCli", "studio_mcp.py")


def _save_names(names):
    os.makedirs(STATE_DIR, exist_ok=True)
    with _Mutex():
        with open(os.path.join(STATE_DIR, "names.json"), "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, indent=1)


def _ask_mcp_studios():
    """直接问 Studio MCP 的 list_roblox_studios（走 tools/StudioMcpCli），把 id → 名字记进 names.json。
    命令行 MCP 不经过钩子，names.json 里没有记录时靠这里补。失败返回 None。"""
    if not os.path.isfile(MCP_CLI):
        return None
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("STUDIO_ID", None)
    try:
        r = subprocess.run([sys.executable, MCP_CLI, "call", "list_roblox_studios", "{}"],
                           capture_output=True, timeout=60, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    text = r.stdout.decode("utf-8", "replace")
    found = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        for s in data.get("studios") or []:
            if s.get("id"):
                found[s["id"]] = (s.get("name") or "").strip()
    if not found:
        return None
    names = _names()
    names.update(found)
    _save_names(names)
    return found


def _match_studio(q, names, known):
    """完整 id 精确命中；否则按 id 前缀或名字片段（不分大小写）找。返回命中的 id 列表。"""
    pool = set(names) | set(known)
    if q in pool:
        return [q]
    ql = q.lower()
    return sorted(sid for sid in pool if sid.lower().startswith(ql) or ql in (names.get(sid) or "").lower())


def _resolve_studio(args, required=True):
    q = _opt(args, "--studio")
    if not q:
        if required:
            sys.exit("缺 --studio（studio_id、id 前缀，或 list_roblox_studios 里名字的一部分，名字里带 placeId）")
        return None
    q = q.strip()
    names, known = _names(), _all_studios()
    hits = _match_studio(q, names, known)
    if len(hits) != 1:
        # 本地记录匹配不到唯一（命令行 MCP 不走钩子，names.json 可能没有 / 过时）：问一次 MCP 再匹配
        live = _ask_mcp_studios()
        if live is not None:
            names = _names()
            hits = _match_studio(q, {k: names.get(k, "") for k in live}, [])
            if not hits:
                hits = _match_studio(q, names, known)
    if len(hits) == 1:
        return hits[0]
    if len(q) == 36 and q.count("-") == 4:
        return q  # 完整 id：Studio 当前不在线也照用
    if hits:
        lines = "\n".join(f"  {sid}  {names.get(sid) or '?'}" for sid in hits)
        sys.exit(f"「{q}」匹配到 {len(hits)} 个 Studio，写长一点的 id 前缀或名字片段：\n{lines}")
    cand = "\n".join(f"  {sid}  {n or '?'}" for sid, n in names.items()) or "  （没有记录，MCP 也没问到）"
    sys.exit(f"找不到匹配「{q}」的 Studio。已知的：\n{cand}")


def cmd_status():
    names = _names()
    sids = _all_studios()
    if not sids:
        print("没有任何占用记录。")
        return
    with _Mutex():
        for sid in sids:
            st = _load(sid)
            _prune(st)
            _save(st)
            print(f"== {names.get(sid, '?')}  [{sid}]")
            p = st["play"]
            print(f"  Play : {_who(p['owner']) + '，' + _ago(p['since']) + '开始，最后活动 ' + _ago(p['last']) if p else '空闲'}")
            if st["edit"]:
                for o, l in st["edit"].items():
                    print(f"  Edit : {_who(o)}，最后改动 {_ago(l['last'])}")
            else:
                print("  Edit : 无")
            for i, q in enumerate(st["queue"]):
                print(f"  排队{i + 1}: {_who(q['owner'])} 等 {q['want']}，{_ago(q['since'])}开始")
            if st["seen"]:
                print("  最近碰过: " + "，".join(f"{_who(o)}({_ago(t)})" for o, t in st["seen"].items()))


def cmd_wait(args):
    studio = _resolve_studio(args)
    me = _cli_owner(args)
    timeout = float(_opt(args, "--timeout", "900"))
    start = _now()
    last_msg = None
    while True:
        with _Mutex():
            st = _load(studio)
            _prune(st)
            _enqueue(st, me)
            blocker = _play_blocker(st, me)
            _save(st)
        if not blocker:
            print("轮到你了：现在可以 start_stop_play(true)（2 分钟内不开会被移出队列）。" + _tests_brief(me))
            return 0
        if blocker != last_msg:
            print(blocker, flush=True)
            last_msg = blocker
        if _now() - start > timeout:
            print("等待超时。", flush=True)
            return 2
        time.sleep(5)


def cmd_acquire(args, hold_only=False):
    what = args[0] if args and args[0] in ("play", "edit") else sys.exit("要写 play 或 edit")
    studio = _resolve_studio(args)
    me = _cli_owner(args)
    minutes = float(_opt(args, "--minutes", "0"))
    note = _opt(args, "--note")
    now = _now()
    if note:
        _set_note(me, note)
    with _Mutex():
        st = _load(studio)
        _prune(st)
        if what == "play":
            if hold_only:
                if not st["play"] or st["play"]["owner"] != me:
                    sys.exit("你没有这个 Studio 的 Play 锁，不能 hold。")
            else:
                blocker = _play_blocker(st, me)
                if blocker:
                    _enqueue(st, me)
                    _save(st)
                    print(blocker + " 已排队。")
                    return 1
                _dequeue(st, me)
                st["play"] = {"owner": me, "since": now, "last": now}
            if minutes:
                st["play"]["until"] = now + minutes * 60
                st["play"]["last"] = now
        else:
            if st["play"] and st["play"]["owner"] != me:
                _save(st)
                print(f"{_who(st['play']['owner'])} 正在 Play，Edit 不可用。")
                return 1
            lease = st["edit"].setdefault(me, {"since": now})
            lease["last"] = now
            if minutes:
                lease["until"] = now + minutes * 60
        _save(st)
    print(f"已{'延长' if hold_only else '拿到'} {what} 锁：{_who(me)}" + (f"，保持 {minutes:g} 分钟" if minutes else ""))
    return 0


def cmd_takeover(args):
    studio = _resolve_studio(args)
    me = _cli_owner(args)
    now = _now()
    with _Mutex():
        st = _load(studio)
        _prune(st)
        if st["play"] and st["play"]["owner"] != me:
            sys.exit(f"Play 锁在 {_who(st['play']['owner'])} 手里且没失效，不能接管；先 SendMessage 问它。")
        st["play"] = {"owner": me, "since": now, "last": now, "takeover": True}
        _save(st)
    print("已接管 Play 锁，现在可以 start_stop_play(false)。")


def _set_note(me, note):
    os.makedirs(STATE_DIR, exist_ok=True)
    with _Mutex():
        notes = _notes()
        notes[me] = note
        with open(os.path.join(STATE_DIR, "notes.json"), "w", encoding="utf-8") as f:
            json.dump(notes, f, ensure_ascii=False, indent=1)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")  # sys.exit("…") 的中文报错走 stderr
    except AttributeError:
        pass
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 0
    cmd, rest = args[0], args[1:]
    if cmd == "hook":
        hook()
        return 0
    if cmd == "status":
        cmd_status()
        return 0
    if cmd == "wait":
        return cmd_wait(rest[1:] if rest and rest[0] == "play" else rest)
    if cmd == "acquire":
        return cmd_acquire(rest)
    if cmd == "hold":
        return cmd_acquire(rest, hold_only=True)
    if cmd == "release":
        what = rest[0] if rest and rest[0] in ("play", "edit", "all") else "all"
        sid = _resolve_studio(rest, required=False)
        for line in _release(_cli_owner(rest), what, [sid] if sid else None) or ["没有你名下的锁。"]:
            print(line)
        return 0
    if cmd == "note":
        words = _positional(rest)
        if any(w.startswith("-") for w in words):
            sys.exit("用法：note \"线名 + 在做什么\"，不接其它参数。")
        _set_note(_cli_owner(rest), words[0] if words else "")
        print("已设置说明。")
        return 0
    if cmd == "test":
        return cmd_test(rest)
    if cmd == "takeover":
        cmd_takeover(rest[1:] if rest and rest[0] == "play" else rest)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
