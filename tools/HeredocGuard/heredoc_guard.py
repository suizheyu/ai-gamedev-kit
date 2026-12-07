# -*- coding: utf-8 -*-
"""Claude Code PreToolUse 钩子：拦下用 heredoc / here-string 内联长脚本的命令。

为什么：内联脚本要过 shell、Python 两层转义，引号和反斜杠很容易写坏；写坏时 Bash 只报 unexpected EOF，
后面的检查照样通过，看起来像成功了（2026-11-16 起犯了 7 次）。超过 LIMIT 行的脚本一律用 Write 写成文件再运行。

拦的情况（正文超过 LIMIT 行，或 heredoc 没有结束行）：
  Bash：python / node / bash / sh / lua / luau 读 heredoc，或 cat / tee 把 heredoc 写进文件
  PowerShell：here-string（@' '@ / @" "@）管道给解释器，或交给 Set-Content / Out-File / Add-Content / > 写文件
放行：git、gh 命令（提交说明、PR 正文本来就该这么写），以及不喂解释器、不写文件的 heredoc。

用法：python heredoc_guard.py          作为钩子，从 stdin 读事件 JSON
      python heredoc_guard.py --test   跑自带的正反例
"""
import json
import re
import sys

LIMIT = 8
INTERP = r"(?:python3?|py|node|bash|sh|lua|luau|ruby|perl|pwsh|powershell)(?:\.exe)?"
TIP = (
    "[HeredocGuard] 这条命令用 heredoc / here-string 内联了一段 {n} 行的脚本{extra}。\n"
    "超过 {limit} 行的脚本先用 Write 工具写成文件（放 scratchpad），再运行：python 文件.py || exit 1。\n"
    "内联脚本要过 shell 和解释器两层转义，写坏时只报 unexpected EOF，后面的检查照样通过。\n"
    "git / gh 的提交说明不受影响。"
)

BASH_HEAD = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
PS_HEAD = re.compile(r"@(['\"])[ \t]*\r?\n")


def _first_cmd(command):
    return command.lstrip().split(None, 1)[0].lower() if command.strip() else ""


def _segment_before(command, pos):
    """heredoc 起点所在的那一段命令（从上一个 ; && || 换行 到起点）。"""
    start = max(command.rfind(s, 0, pos) for s in (";", "&&", "||", "\n"))
    return command[start + 1 : pos]


def _bash(command):
    lines = command.split("\n")
    offsets, total = [], 0
    for ln in lines:
        offsets.append(total)
        total += len(ln) + 1
    for m in BASH_HEAD.finditer(command):
        seg = _segment_before(command, m.start())
        rest_of_line = command[m.end() : command.find("\n", m.end()) if "\n" in command[m.end() :] else len(command)]
        feeds = re.search(r"(?:^|[\s|(/\\])" + INTERP + r"\b", seg, re.I)
        writes = re.search(r"\b(?:cat|tee)\b", seg) and (">" in seg or ">" in rest_of_line or "tee" in seg)
        if not (feeds or writes):
            continue
        idx = max(i for i, o in enumerate(offsets) if o <= m.start())
        tag, strip = m.group(3), m.group(1) == "-"
        body, closed = 0, False
        for ln in lines[idx + 1 :]:
            if (ln.lstrip("\t") if strip else ln).rstrip("\r") == tag:
                closed = True
                break
            body += 1
        if body > LIMIT or not closed:
            return body, "" if closed else "，而且没找到结束行 " + tag
    return None


def _powershell(command):
    for m in PS_HEAD.finditer(command):
        quote = m.group(1)
        close = re.search(r"\r?\n" + re.escape(quote) + "@", command[m.end() - 1 :])
        body_text = command[m.end() : m.end() - 1 + close.start()] if close else command[m.end() :]
        body = body_text.count("\n") + 1
        after = command[m.end() - 1 + close.end() :] if close else ""
        after_line = after.split("\n", 1)[0]
        before = _segment_before(command, m.start())
        feeds = re.search(r"\|\s*&?\s*['\"]?[\w:\\/. -]*?" + INTERP + r"\b", after_line, re.I)
        writes = re.search(r"\b(?:Set-Content|Out-File|Add-Content)\b|>", after_line, re.I) or re.search(
            r"\b(?:Set-Content|Out-File|Add-Content)\b", before, re.I
        )
        if not (feeds or writes):
            continue
        if body > LIMIT or not close:
            return body, "" if close else "，而且没找到结束行 " + quote + "@"
    return None


def check(tool, command):
    """返回拦截提示；放行返回 None。"""
    if not command or _first_cmd(command) in ("git", "gh"):
        return None
    hit = _bash(command) if tool == "Bash" else _powershell(command) if tool == "PowerShell" else None
    if not hit:
        return None
    n, extra = hit
    return TIP.format(n=n, extra=extra, limit=LIMIT)


def _selftest():
    long_py = "\n".join(f"print({i})" for i in range(12))
    short_py = "\n".join(f"print({i})" for i in range(3))
    cases = [
        ("Bash", f"python - <<'EOF'\n{long_py}\nEOF", True),
        ("Bash", f"cd /x && python3 <<EOF\n{long_py}\nEOF\necho ok", True),
        ("Bash", f"cat > /tmp/a.py <<'PY'\n{long_py}\nPY", True),
        ("Bash", f"cat <<'PY' > a.py\n{long_py}\nPY", True),
        ("Bash", f"tee a.luau <<'X' >/dev/null\n{long_py}\nX", True),
        ("Bash", f"python - <<'EOF'\n{short_py}\nEOF", False),
        ("Bash", f"python - <<'EOF'\n{short_py}\n", True),
        ("Bash", f"git commit -m \"$(cat <<'EOF'\n{long_py}\nEOF\n)\"", False),
        ("Bash", f"gh pr create --body \"$(cat <<'EOF'\n{long_py}\nEOF\n)\"", False),
        ("Bash", f"cat <<'EOF'\n{long_py}\nEOF", False),
        ("Bash", "echo 'a << b' && ls", False),
        ("Bash", f"python -<<-EOF\n\t{long_py}\n\tEOF", True),
        ("PowerShell", f"@'\n{long_py}\n'@ | python -", True),
        ("PowerShell", f"@\"\n{long_py}\n\"@ | Set-Content a.py", True),
        ("PowerShell", f"Set-Content a.py @'\n{long_py}\n'@", True),
        ("PowerShell", f"@'\n{short_py}\n'@ | python -", False),
        ("PowerShell", f"git commit -m @'\n{long_py}\n'@", False),
        ("PowerShell", f"$x = @'\n{long_py}\n'@\nWrite-Output $x", False),
        ("PowerShell", "Get-ChildItem", False),
        ("Read", "python - <<'EOF'", False),
    ]
    bad = 0
    for tool, cmd, want in cases:
        got = check(tool, cmd) is not None
        if got != want:
            bad += 1
            print("不符", tool, repr(cmd[:60]), "拦" if got else "放", "应", "拦" if want else "放")
    print(f"用例 {len(cases)}，不符 {bad}")
    return bad == 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    if "--test" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        sys.exit(0)  # 读不懂就放行，钩子自己不能挡住正常工作
    tip = check(event.get("tool_name", ""), (event.get("tool_input") or {}).get("command", ""))
    if tip:
        sys.stderr.write(tip + "\n")
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
