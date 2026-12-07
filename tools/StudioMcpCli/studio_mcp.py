"""Talk to Roblox Studio's MCP server (StudioMCP.exe via %LOCALAPPDATA%\\Roblox\\mcp.bat) from the command line,
for sessions where the agent host has not loaded the Studio MCP tools.

Usage:
  python tools/StudioMcpCli/studio_mcp.py list
  python tools/StudioMcpCli/studio_mcp.py call TOOL '{"arg": 1}'
  python tools/StudioMcpCli/studio_mcp.py luau FILE.luau [Edit|Server|Client]   # execute_luau with the file's source
  python tools/StudioMcpCli/studio_mcp.py serve [--idle 600]                    # 常驻：一直连着 Studio，别的调用转给它
  python tools/StudioMcpCli/studio_mcp.py stop                                  # 停掉常驻进程
Set STUDIO_ID (from `call list_roblox_studios`) to target one Studio; it is added to every call.

时断时续的原因（2026-11-27 实测）：每次调用都新起一个 StudioMCP，上一个退出后 Studio 插件要 3~4 秒才重连到新进程，
这段时间里 list_roblox_studios 是空的，execute_luau 报「No Roblox Studio instances are connected」。所以：
  - 每次调用前先等 Studio 连上（设了 STUDIO_ID 就等那一个），调用中途掉线就在同一个时间预算里重试。
    等多久：环境变量 STUDIO_WAIT，默认 20 秒。
  - 默认自动在后台起一个常驻进程（serve），后面的调用转给它，Studio 一直连着，不用每次等 3 秒；
    所有调用在常驻进程里排队执行，不会两个 MCP 调用并发打到同一个 Studio。空闲 10 分钟自动退出。
    不想要常驻：STUDIO_MCP_NODAEMON=1。端口：STUDIO_MCP_PORT，默认 47731。
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BAT = os.path.join(os.environ["LOCALAPPDATA"], "Roblox", "mcp.bat")
STUDIO = os.environ.get("STUDIO_ID")  # list_roblox_studios id; several Studios may be open at once
WAIT = float(os.environ.get("STUDIO_WAIT", "20"))
PORT = int(os.environ.get("STUDIO_MCP_PORT", "47731"))
NO_DAEMON = os.environ.get("STUDIO_MCP_NODAEMON") == "1"
POLL = 0.25
NOT_CONNECTED = "No Roblox Studio instances are connected"
CALL_TIMEOUT = 600  # execute_luau 里跑用例、等 Play，可能要几分钟


class Client:
    """直接起一个 StudioMCP 子进程，stdio JSON-RPC。"""

    def __init__(self):
        self.p = subprocess.Popen(["cmd.exe", "/c", BAT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)
        self.n = 0
        self.lines = []
        self.cv = threading.Condition()
        self.quiet = False
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.p.stderr:
            text = line.decode("utf-8", "replace")
            # 关进程时的 WebSocket reset、等不到 init 回复都是重连过程里的正常噪音
            if not self.quiet and " WARN " not in text and " INFO " not in text:
                sys.stderr.write("[mcp-stderr] " + text)

    def _read(self):
        for line in self.p.stdout:
            with self.cv:
                self.lines.append(line.decode("utf-8", "replace"))
                self.cv.notify_all()

    def alive(self):
        return self.p.poll() is None

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.p.stdin.flush()
        return None if notify else self.wait(self.n)

    def wait(self, rid, timeout=CALL_TIMEOUT):
        end = time.time() + timeout
        with self.cv:
            while time.time() < end:
                for i, line in enumerate(self.lines):
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("id") == rid:
                        del self.lines[i]
                        return m
                if not self.alive():
                    raise RuntimeError("StudioMCP 进程退出了")
                self.cv.wait(1)
        raise TimeoutError(f"no reply to {rid}")

    def start(self):
        self.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "devkit-cli", "version": "2"}})
        self.send("notifications/initialized", notify=True)

    def close(self):
        # 先关 stdin 让它自己退（比直接杀掉重连快约 1 秒），等不到再杀
        self.quiet = True
        try:
            self.p.stdin.close()
            self.p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            try:
                self.p.terminate()
            except OSError:
                pass


# ---------- 等 Studio 连上、掉线重试 ----------

def _text(reply):
    return "".join(c.get("text", "") for c in (reply.get("result") or {}).get("content", []) if c.get("type") == "text")


def _studios(reply):
    try:
        return json.loads(_text(reply)).get("studios") or []
    except ValueError:
        return []


def wait_ready(send, deadline, want=None):
    """轮询 list_roblox_studios，直到有 Studio（want 给了就等到那个 id）。返回最后一次的回复。"""
    while True:
        reply = send("tools/call", {"name": "list_roblox_studios", "arguments": {}})
        ids = [s.get("id") for s in _studios(reply)]
        if ids and (not want or want in ids):
            return reply, True
        if time.time() >= deadline:
            return reply, False
        time.sleep(POLL)


def call_tool(send, name, args):
    deadline = time.time() + WAIT
    want = args.get("studio_id")
    while True:
        listing, ok = wait_ready(send, deadline, want)
        if name == "list_roblox_studios" and not args.get("studio_id"):
            return listing
        if not ok:
            seen = [f"{s.get('id')} placeId {s.get('placeId')}" for s in _studios(listing)]
            hint = f"；现在连着的：{', '.join(seen)}" if seen else ""
            sys.stderr.write(f"[studio_mcp] {WAIT:.0f} 秒内没等到 Studio{'（' + want + '）' if want else ''}连上{hint}\n")
            return listing if name == "list_roblox_studios" else {"result": {"isError": True, "content": [
                {"type": "text", "text": f"{NOT_CONNECTED}（等了 {WAIT:.0f} 秒）"}]}}
        reply = send("tools/call", {"name": name, "arguments": args})
        if NOT_CONNECTED in _text(reply) and time.time() < deadline:
            time.sleep(POLL)
            continue
        return reply


# ---------- 常驻进程 ----------

def _daemon_url(path):
    return f"http://127.0.0.1:{PORT}{path}"


def daemon_send_factory():
    """常驻进程在就返回一个 send 函数，不在返回 None。"""
    try:
        with urllib.request.urlopen(_daemon_url("/ping"), timeout=1) as r:
            if json.loads(r.read()).get("studio_mcp") != 2:
                return None
    except (OSError, ValueError, urllib.error.URLError):
        return None

    def send(method, params=None, notify=False):
        if notify:
            return None
        body = json.dumps({"method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(_daemon_url("/rpc"), data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=CALL_TIMEOUT + 30) as r:
            return json.loads(r.read())
    return send


def spawn_daemon():
    """后台起一个常驻进程（独立进程组，不随本次命令退出）。不等它就绪，这次调用照常直连。"""
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve"], creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
    except OSError:
        pass


def serve(idle):
    lock = threading.Lock()
    state = {"client": None, "last": time.time()}

    def client():
        c = state["client"]
        if c is None or not c.alive():
            c = Client()
            c.quiet = True
            c.start()
            state["client"] = c
        return c

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, obj, code=200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/ping":
                self._reply({"studio_mcp": 2, "pid": os.getpid()})
            elif self.path == "/stop":
                self._reply({"ok": True})
                threading.Thread(target=httpd.shutdown, daemon=True).start()
            else:
                self._reply({"error": "not found"}, 404)

        def do_POST(self):
            if self.path != "/rpc":
                return self._reply({"error": "not found"}, 404)
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            with lock:  # 一次只跑一个调用，别让两个调用并发打到同一个 Studio
                state["last"] = time.time()
                try:
                    reply = client().send(req["method"], req.get("params"))
                except Exception as e:  # 子进程挂了：下次调用重起
                    state["client"] = None
                    reply = {"error": {"message": f"常驻进程调用失败：{e}"}}
                state["last"] = time.time()
            self._reply(reply)

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        return  # 端口已被占：多半已有常驻进程
    client()

    def reaper():
        while True:
            time.sleep(5)
            if not lock.locked() and time.time() - state["last"] > idle:
                httpd.shutdown()
                return
    threading.Thread(target=reaper, daemon=True).start()
    try:
        httpd.serve_forever()
    finally:
        if state["client"]:
            state["client"].close()


# ---------- 输出 ----------

def show(reply):
    if "error" in reply:
        print("ERROR", json.dumps(reply["error"], ensure_ascii=False))
        return
    res = reply["result"]
    for c in res.get("content", []):
        if c.get("type") == "text":
            print(c["text"])
        elif c.get("type") == "image":
            path = os.environ.get("MCP_IMG", "studio_shot.png")
            import base64
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(c["data"]))
            print("[image saved]", path)
    if res.get("isError"):
        print("[isError]")


def warn_require(args):
    """Play 里 require 到的是没 Init 的模块副本（踩坑统计里复发最多的一条，记了 17 次）；命令行不走 StudioLock 钩子，在这里提醒。"""
    code = str(args.get("code") or "")
    if args.get("datamodel_type") in ("Client", "Server") and "require(" in code \
            and any(k in code for k in ("UtilsSystem", "NetWork", "AllSideCode")):
        sys.stderr.write("[studio_mcp] 提醒：Play 里 require 到的是模块新副本（没 Init、状态为空），读到的状态不可信，"
                         "还会刷「未注册 ClientRemoteEvent」污染报错统计。要读真实状态用工程的调试桥（`TestService.DebugBridgeServer / DebugBridgeClient`，见框架说明「检查工具」）或临时 Script 探针。\n")


def main():
    for stream in (sys.stdout, sys.stderr):  # 被管道接走时 Windows 默认按 GBK 输出，中文提示会成乱码
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    cmd = sys.argv[1]
    if cmd == "serve":
        idle = float(sys.argv[sys.argv.index("--idle") + 1]) if "--idle" in sys.argv else 600
        serve(idle)
        return
    if cmd == "stop":
        try:
            urllib.request.urlopen(_daemon_url("/stop"), timeout=2)
            print("已停掉常驻进程")
        except (OSError, urllib.error.URLError):
            print("没有常驻进程")
        return

    send = None if NO_DAEMON else daemon_send_factory()
    c = None
    if send is None:
        if not NO_DAEMON:
            spawn_daemon()
        c = Client()
        c.start()
        send = c.send
    try:
        if cmd == "list":
            r = send("tools/list", {})
            for t in r["result"]["tools"]:
                print("-", t["name"], ":", t.get("description", "")[:160].replace("\n", " "))
                print("   args:", json.dumps(t.get("inputSchema", {}).get("properties", {}), ensure_ascii=False)[:300])
        elif cmd == "call":
            args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
            if STUDIO and "studio_id" not in args and sys.argv[2] != "list_roblox_studios":
                args["studio_id"] = STUDIO
            if sys.argv[2] == "execute_luau":
                warn_require(args)
            show(call_tool(send, sys.argv[2], args))
        elif cmd == "luau":
            with open(sys.argv[2], encoding="utf-8") as fh:
                src = fh.read()
            args = {"code": src, "datamodel_type": sys.argv[3] if len(sys.argv) > 3 else "Edit"}
            if STUDIO:
                args["studio_id"] = STUDIO
            warn_require(args)
            show(call_tool(send, "execute_luau", args))
    finally:
        if c:
            c.close()


if __name__ == "__main__":
    main()
