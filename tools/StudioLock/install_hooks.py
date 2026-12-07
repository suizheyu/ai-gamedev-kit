# -*- coding: utf-8 -*-
"""把 StudioLock 钩子合并进 ~/.claude/settings.json（幂等：已装就不重复加；不动其它配置）。
用法：python install_hooks.py          安装
      python install_hooks.py --remove 卸载
"""
import json
import os
import sys

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "studio_lock.py").replace("\\", "/")
CMD = f'python "{SCRIPT}" hook'
SETTINGS = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
WANT = {
    "PreToolUse": "mcp__Roblox_Studio__.*",
    "PostToolUse": "mcp__Roblox_Studio__list_roblox_studios",
    "Stop": None,
    "SessionEnd": None,
}


def _is_ours(group):
    return any("studio_lock.py" in (h.get("command") or "") for h in group.get("hooks", []))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    remove = "--remove" in sys.argv
    try:
        with open(SETTINGS, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    hooks = data.setdefault("hooks", {})
    for event, matcher in WANT.items():
        groups = [g for g in hooks.get(event, []) if not _is_ours(g)]
        if not remove:
            group = {"hooks": [{"type": "command", "command": CMD, "timeout": 10}]}
            if matcher:
                group = {"matcher": matcher, **group}
            groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if not hooks:
        data.pop("hooks", None)
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(("已卸载" if remove else "已安装") + f" StudioLock 钩子：{SETTINGS}")
    print("新开的 Claude Code 会话生效；已经在跑的会话可能要重开才会加载。")


if __name__ == "__main__":
    main()
