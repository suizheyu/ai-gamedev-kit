"""studio_launch_guard 自测：python test_studio_launch_guard.py"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from studio_launch_guard import check  # noqa: E402

BLOCK = [
    ("mcp__computer-use__open_application", {"app": "Roblox Studio"}),
    ("mcp__computer-use__open_application", {"app": "RobloxStudioBeta"}),
    ("PowerShell", {"command": 'Start-Process "C:\\Program Files (x86)\\Roblox\\Versions\\v1\\RobloxStudioBeta.exe"'}),
    ("PowerShell", {"command": "& 'C:\\Users\\a\\AppData\\Local\\Roblox\\RobloxStudioInstaller.exe'"}),
    ("PowerShell", {"command": "Start-Process -FilePath RobloxStudioBeta.exe -ArgumentList x"}),
    ("Bash", {"command": "start roblox-studio:1+launchmode:edit"}),
    ("Bash", {"command": "explorer.exe roblox-studio:1"}),
]
ALLOW = [
    ("mcp__computer-use__open_application", {"app": "Notepad"}),
    ("PowerShell", {"command": 'Get-Process | Where-Object { $_.ProcessName -match "RobloxStudio" }'}),
    ("Bash", {"command": "python - <<'EOF'\nadd='禁止（open_application、Start-Process、roblox-studio: 协议都不行）'\nEOF"}),
    ("Bash", {"command": 'git commit -m "记录 Start-Process 拉起 RobloxStudioBeta.exe 的事故"'}),
    ("Bash", {"command": "grep -n StudioLaunchGuard AGENTS.md"}),
]

fails = [c for c in BLOCK if not check(*c)] + [c for c in ALLOW if check(*c)]
for c in fails:
    print("FAIL", c)
print("PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
