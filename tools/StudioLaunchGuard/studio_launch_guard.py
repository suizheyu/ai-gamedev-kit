"""Studio 已在运行时禁止 agent 再唤起 Roblox Studio（Claude Code PreToolUse 钩子）。
没有 Studio 在跑时放行（要开新的 Studio 可以开）。

为什么：在 Windows 上用桌面控制的「打开应用」拉 Roblox Studio，实际启动的是 RobloxStudioInstaller，
它会把正在运行的所有 Studio 实例关掉重启，没保存的场景改动和别的线的工作都会受影响。
（本机 2026-11-18 已记过一次、只写成文字；另一份 DevKit 2026-11-30 又犯，三个 Studio 全被重启）

拦什么：
- mcp__computer-use__open_application：app 名里带 roblox studio / robloxstudio
- Bash / PowerShell：命令里启动 RobloxStudio*.exe / RobloxStudioInstaller / roblox-studio: 协议

Studio 要切到前台、要重开场景，交给用户做；agent 只用 Studio MCP 操作已打开的实例。
用法：由 tools/RulesSync/install_claude.py --hooks 挂到 settings.json 的 PreToolUse，被拦时退出码 2，原因写 stderr。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

REASON = (
    "[StudioLaunchGuard] Studio 已经开着，不要再唤起它：Windows 上会启动 RobloxStudioInstaller，"
    "把正在运行的全部 Studio 关掉重启（2026-11-30 事故）。"
    "已打开的场景直接用 Studio MCP 操作；需要 Studio 到前台或点插件按钮，在回复里请用户做。"
)

APP_PATTERN = re.compile(r"roblox\s*studio|robloxstudio", re.IGNORECASE)
# 只拦「启动」，不拦查进程（Get-Process / tasklist 里出现 RobloxStudio 是正常的只读查询）
# 启动命令后面紧跟的第一个参数（可带引号和路径，路径里不能有空白以外的分隔）就是 Studio 才拦，
# 避免把文档、提交说明里同一行提到这两个词的文字误拦
SHELL_PATTERN = re.compile(
    r"(?:\bstart-process|\bstart|\binvoke-item|\bexplorer(?:\.exe)?|&)\s+"
    r"(?:-filepath\s+)?"
    r"(?:\"[^\"\n]*(?:robloxstudio|roblox-studio:)[^\"\n]*\""
    r"|'[^'\n]*(?:robloxstudio|roblox-studio:)[^'\n]*'"
    r"|[^\s\"'|;`]*(?:robloxstudio|roblox-studio:))",
    re.IGNORECASE,
)


def check(tool_name: str, tool_input: dict) -> bool:
    """返回 True 表示要拦"""
    if tool_name == "mcp__computer-use__open_application":
        return bool(APP_PATTERN.search(str(tool_input.get("app", ""))))
    if tool_name in ("Bash", "PowerShell"):
        return bool(SHELL_PATTERN.search(str(tool_input.get("command", ""))))
    return False


def studio_running() -> bool:
    """本机已有 RobloxStudioBeta 进程。查不了时按「在运行」处理，宁可多拦"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq RobloxStudioBeta.exe", "/NH"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return "robloxstudiobeta.exe" in out.lower()


def main() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return 0
    if check(str(data.get("tool_name", "")), data.get("tool_input") or {}) and studio_running():
        sys.stderr.buffer.write(REASON.encode("utf-8"))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
