# -*- coding: utf-8 -*-
"""Claude Code 的钩子和 skill 链接（规则 / 子 agent 的分发仍由 同步规则.bat → sync-rules.ps1 做）。幂等，可反复跑。

  python install_claude.py                 只看状态，不改任何东西
  python install_claude.py --skills        skills/<名> → ~/.claude/skills/<名>（目录链接，改源头立即生效，不会有过期副本）
  python install_claude.py --hooks         HOOKS 表 → ~/.claude/settings.json（只增删本表管的条目，改前留 settings.json.bak）
  python install_claude.py --remove-hooks  只卸载本表管的钩子
StudioLock 的钩子仍用它自己的 tools/StudioLock/安装钩子.bat（会拦截、排队 Studio 调用，要装时单独装）。
"""
import json
import os
import shutil
import subprocess
import sys
import filecmp
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
TOOLS = KIT / "tools"
HOME = Path.home()
CLAUDE = HOME / ".claude"

# 钩子表：脚本（相对 tools/）、参数、要挂的事件和 matcher（None = 不带 matcher）
HOOKS = [
    ("HeredocGuard/heredoc_guard.py", "", [
        ("PreToolUse", "Bash|PowerShell"),
    ]),
    ("StudioLaunchGuard/studio_launch_guard.py", "", [
        ("PreToolUse", "mcp__computer-use__open_application|Bash|PowerShell"),
    ]),
]

FAILED = []
SKILL_SOURCES = [p for p in sorted((KIT / "skills").iterdir()) if (p / "SKILL.md").is_file()]


def _same_tree(a: Path, b: Path) -> bool:
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    return not mismatch and not errors and all(_same_tree(a / d, b / d) for d in cmp.common_dirs)


def sync_skills():
    print("skill（目录链接到 ~/.claude/skills）：")
    root = CLAUDE / "skills"
    root.mkdir(parents=True, exist_ok=True)
    for src in SKILL_SOURCES:
        link = root / src.name
        if os.path.isjunction(link) or link.is_symlink():
            if Path(os.path.realpath(link)) == src.resolve():
                print(f"  =  {link}")
                continue
            os.rmdir(link)  # 只删链接本身，不碰目标
        elif link.exists():
            if not _same_tree(src, link):
                print(f"  !! {link} 是一份和源头不同的副本，没动它；确认没有独有内容后删掉再跑")
                continue
            shutil.rmtree(link)  # 和源头逐字节相同的副本，换成链接不丢东西
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(src)], capture_output=True)
        print(f"  {'-> ' if r.returncode == 0 else '!! 失败 '}{link} => {src}")
        if r.returncode != 0:
            FAILED.append(str(link))


def _cmd(script: str, arg: str) -> str:
    path = str(TOOLS / script).replace("\\", "/")
    return f'python "{path}"' + (f" {arg}" if arg else "")


def _is_ours(group) -> bool:
    # 按完整路径认，别人自己写的同名脚本钩子不会被误删
    ours = {_cmd(s, a) for s, a, _ in HOOKS}
    return any((h.get("command") or "") in ours for h in group.get("hooks", []))


def sync_hooks(remove=False):
    settings = CLAUDE / "settings.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except ValueError as e:
        print(f"钩子：\n  !! {settings} 不是合法 JSON（{e}），跳过钩子同步，修好后再跑")
        FAILED.append(str(settings))
        return
    old = json.dumps(data, ensure_ascii=False, indent=2)
    hooks = data.setdefault("hooks", {})
    want = {}
    for script, arg, events in HOOKS:
        for event, matcher in events:
            group = {"hooks": [{"type": "command", "command": _cmd(script, arg), "timeout": 10}]}
            want.setdefault(event, []).append({"matcher": matcher, **group} if matcher else group)
    for event in set(hooks) | set(want):
        groups = [g for g in hooks.get(event, []) if not _is_ours(g)] + ([] if remove else want.get(event, []))
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if not hooks:
        data.pop("hooks", None)
    new = json.dumps(data, ensure_ascii=False, indent=2)
    print("钩子：")
    if new == old:
        print(f"  =  {settings}")
        return
    if settings.is_file():
        shutil.copy2(settings, settings.with_name("settings.json.bak"))
    settings.write_text(new + "\n", encoding="utf-8", newline="\n")
    print(f"  -> {settings}（{'已卸载' if remove else '已更新'}，新开的 Claude Code 会话生效）")


def status():
    try:
        data = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    installed = {h.get("command") for groups in (data.get("hooks") or {}).values()
                 for g in groups for h in g.get("hooks", [])}
    print("钩子：")
    for script, arg, _ in HOOKS + [("StudioLock/studio_lock.py", "hook", [])]:
        print(f"  {'已装' if _cmd(script, arg) in installed else '未装'}  {script}")
    print("skill 链接（~/.claude/skills）：")
    for src in SKILL_SOURCES:
        link = CLAUDE / "skills" / src.name
        kind = "已链接" if (os.path.isjunction(link) or link.is_symlink()) else ("有副本" if link.exists() else "未链接")
        print(f"  {kind}  {src.name}")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    if sys.version_info < (3, 12):
        sys.exit("需要 Python 3.12+（用到 os.path.isjunction）")
    args = set(sys.argv[1:])
    bad = args - {"--skills", "--hooks", "--remove-hooks"}
    if bad:
        sys.exit(f"不认的参数：{' '.join(sorted(bad))}\n{__doc__}")
    if "--remove-hooks" in args:
        sync_hooks(remove=True)
    else:
        if "--skills" in args:
            sync_skills()
        if "--hooks" in args:
            sync_hooks()
    status()
    if FAILED:
        sys.exit("有失败项：" + "；".join(FAILED))


if __name__ == "__main__":
    main()
