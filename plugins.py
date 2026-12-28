"""Plug-ins, of two kinds:

* MCP servers: the open standard used by Claude, VS Code, Cursor and others. They are listed
  in plugins.json, in the same "mcpServers" format those programs use.
* Python files in the plugins folder that define TOOLS = [function, ...].
"""
import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import threading
import time

from common import HOME, Cancelled, Tool, ToolError, clip, kill_tree, write_private

# We offer this version; the server answers with the one it wants, so old and new both work.
MCP_VERSION = "2025-11-25"
JSON_TYPES = {int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


class McpServer:
    def __init__(self, name, conf):
        self.name, self.conf = name, conf
        self.error, self.tools, self.version = "", [], ""
        self.waiting, self.next_id, self.lock = {}, 0, threading.Lock()
        exe = shutil.which(conf["command"])          # also finds npx.cmd on Windows
        if not exe:
            raise ToolError(f"{conf['command']} is not installed.")
        HOME.mkdir(parents=True, exist_ok=True)
        with open(HOME / "plugins.log", "ab") as log:
            self.proc = subprocess.Popen(
                [exe, *map(str, conf.get("args", []))], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=log, env={**os.environ, **conf.get("env", {})},
                **({"start_new_session": True} if os.name == "posix" else {}))
        threading.Thread(target=self.read, daemon=True).start()
        try:
            # Generous: the first start may still be downloading the plug-in.
            hello = self.request("initialize", {
                "protocolVersion": MCP_VERSION, "capabilities": {},
                "clientInfo": {"name": "local-coder", "version": "2"}}, timeout=120)
            self.version = hello.get("protocolVersion", "")
            self.send({"method": "notifications/initialized"})
            self.load_tools()
        except BaseException:
            self.stop()
            raise

    def load_tools(self):
        found, cursor = [], None
        while True:
            page = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout=30)
            found += page.get("tools", [])
            cursor = page.get("nextCursor")
            if not cursor:
                self.tools = found
                return

    def send(self, msg):
        data = json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n"
        try:
            with self.lock:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ToolError(f"The plug-in {self.name} has stopped.") from None

    def lines(self):
        try:
            yield from self.proc.stdout
        except (OSError, ValueError):
            pass                                    # closed by stop()

    def read(self):
        for line in self.lines():
            try:
                msg = json.loads(line)
            except ValueError:
                continue                            # stray print, not a message
            if not isinstance(msg, dict):
                continue
            if "method" not in msg:
                box = self.waiting.pop(msg.get("id"), None)
                if box:
                    box["msg"] = msg
                    box["ready"].set()
            elif "id" in msg:                       # the server asks us something
                answer = {"result": {}} if msg["method"] == "ping" else \
                    {"error": {"code": -32601, "message": "Not supported"}}
                try:
                    self.send({"id": msg["id"], **answer})
                except ToolError:
                    break
            elif msg["method"] == "notifications/tools/list_changed":
                threading.Thread(target=self.reload, daemon=True).start()
        for box in list(self.waiting.values()):
            box["ready"].set()

    def reload(self):
        try:
            self.load_tools()
        except ToolError as e:
            self.error = str(e)

    def request(self, method, params, cancel=None, timeout=300):
        with self.lock:
            self.next_id += 1
            n = self.next_id
        box = self.waiting[n] = {"ready": threading.Event()}
        deadline = time.time() + timeout
        try:
            self.send({"id": n, "method": method, "params": params})
            while not box["ready"].wait(0.1):
                stopped = cancel is not None and cancel.is_set()
                if stopped or time.time() > deadline:
                    self.send({"method": "notifications/cancelled", "params": {"requestId": n}})
                    if stopped:
                        raise Cancelled
                    raise ToolError(f"The plug-in {self.name} took too long.")
                if self.proc.poll() is not None:
                    break
        finally:
            self.waiting.pop(n, None)
        if "msg" not in box:
            raise ToolError(f"The plug-in {self.name} stopped. See {HOME / 'plugins.log'}.")
        if "error" in box["msg"]:
            raise ToolError(str(box["msg"]["error"].get("message", "The plug-in failed.")))
        return box["msg"].get("result") or {}

    def call(self, tool, args, cancel):
        out = self.request("tools/call", {"name": tool, "arguments": args}, cancel)
        parts = []
        for c in out.get("content", []):
            res = c.get("resource") or {}
            parts.append(c.get("text") or res.get("text") or f"[{c.get('type')} result]")
        text = "\n".join(parts) or json.dumps(out.get("structuredContent", "Done."))
        if out.get("isError"):
            raise ToolError(clip(text))
        return clip(text)

    def stop(self):
        if self.proc.poll() is None:
            kill_tree(self.proc)
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def function_tool(fn):
    props, required = {}, []
    for p in inspect.signature(fn).parameters.values():
        props[p.name] = {"type": JSON_TYPES.get(p.annotation, "string")}
        if p.default is p.empty:
            required.append(p.name)
    return {"type": "function", "function": {
        "name": fn.__name__, "description": inspect.getdoc(fn) or fn.__name__,
        "parameters": {"type": "object", "properties": props, "required": required}}}


class Plugins:
    def __init__(self, home=HOME):
        self.file, self.folder = home / "plugins.json", home / "plugins"
        self.servers, self.python, self.errors = {}, {}, {}
        self.lock = threading.Lock()

    def conf(self):
        try:
            return json.loads(self.file.read_text("utf-8")).get("mcpServers", {})
        except FileNotFoundError:
            return {}
        except (ValueError, AttributeError) as e:
            raise ToolError(f"{self.file} is not valid: {e}") from None

    def save(self, conf):
        write_private(self.file, json.dumps({"mcpServers": conf}, indent=2))

    def load(self):
        """Start what should run and stop what should not. Unchanged plug-ins keep running."""
        with self.lock:
            self.errors = {}
            try:
                conf = self.conf()
            except ToolError as e:
                self.errors["plugins.json"], conf = str(e), {}
            for name, server in list(self.servers.items()):
                if conf.get(name) != server.conf or server.proc.poll() is not None:
                    self.servers.pop(name).stop()

            def start(name, c):
                try:
                    if not isinstance(c, dict) or not c.get("command"):
                        raise ToolError("Only plug-ins with a \"command\" work here. For one "
                                        "with a web address, use: npx -y mcp-remote ADDRESS")
                    self.servers[name] = McpServer(name, c)
                except (ToolError, OSError) as e:
                    self.errors[name] = str(e)

            jobs = [threading.Thread(target=start, args=(n, c)) for n, c in conf.items()
                    if n not in self.servers and not (isinstance(c, dict) and c.get("disabled"))]
            for j in jobs:
                j.start()
            for j in jobs:
                j.join()
            self.python = {}
            for f in sorted(self.folder.glob("*.py")) if self.folder.is_dir() else []:
                try:
                    mod_spec = importlib.util.spec_from_file_location(f"plugin_{f.stem}", f)
                    mod = importlib.util.module_from_spec(mod_spec)
                    mod_spec.loader.exec_module(mod)
                    self.python[f.stem] = list(mod.TOOLS)
                except Exception as e:              # a broken plug-in must not stop the app
                    self.errors[f.stem] = f"{type(e).__name__}: {e}"

    def tools(self):
        out = []
        for name, server in list(self.servers.items()):
            trusted = server.conf.get("trusted") is True
            for t in server.tools:
                full = re.sub(r"[^\w-]", "_", f"{name}__{t['name']}")[:64]
                out.append(Tool(
                    {"type": "function", "function": {
                        "name": full, "description": clip(t.get("description") or t["name"], 600),
                        "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}},
                    lambda args, cancel, s=server, n=t["name"]: s.call(n, args, cancel),
                    (lambda args: None) if trusted else
                    lambda args, label=f"{name}: {t['name']}": label))
        for fns in list(self.python.values()):
            for fn in fns:
                out.append(Tool(function_tool(fn),
                                lambda args, cancel, fn=fn: clip(str(fn(**args))),
                                None if getattr(fn, "trusted", False) else
                                lambda args, label=fn.__name__: label))
        return out

    def status(self):
        rows = []
        try:
            conf = self.conf()
        except ToolError:
            conf = {}
        for name, c in conf.items():
            server = self.servers.get(name)
            c = c if isinstance(c, dict) else {}
            rows.append({"name": name, "on": not c.get("disabled"), "trusted": bool(c.get("trusted")),
                         "command": " ".join([str(c.get("command", "")), *map(str, c.get("args", []))]),
                         "tools": len(server.tools) if server else 0,
                         "error": self.errors.get(name) or (server.error if server else "")})
        for name in sorted(set(self.python) | (set(self.errors) - set(conf))):
            rows.append({"name": name, "file": True, "on": name in self.python,
                         "tools": len(self.python.get(name, [])), "error": self.errors.get(name, "")})
        return rows

    def stop(self):
        for server in list(self.servers.values()):
            server.stop()
        self.servers = {}
