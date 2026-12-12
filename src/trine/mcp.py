"""A minimal MCP client over stdio (standard library only).

Implements just what trine needs from the 2025-06-18 spec: spawn a server, ``initialize``,
``notifications/initialized``, ``tools/list`` (with pagination) and ``tools/call``, with
one JSON object per line. Everything a server returns is untrusted data. Whether a call
may run at all is decided by the agent's approval gate, not here.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field

PROTOCOL = "2025-06-18"
MAX_RESULT_CHARS = 8000
MAX_ARGS_CHARS = 8000
INIT_TIMEOUT = 60.0
DEFAULT_CALL_TIMEOUT = 60.0
SAFE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER", "LOGNAME", "SHELL")
_NAME_BAD = re.compile(r"[^A-Za-z0-9_-]")


class McpError(RuntimeError):
    """Server failed to start, timed out, died, or answered with a protocol error."""


def namespaced(server: str, tool: str) -> str:
    return _NAME_BAD.sub("_", f"{server}__{tool}")[:64]


def child_env(extra: dict | None) -> dict:
    """Minimal environment: trine's own API keys are not handed to third-party servers."""
    env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
    env.update({str(k): str(v) for k, v in (extra or {}).items()})
    return env


@dataclass
class McpTool:
    server: str
    name: str  # the server's own name for it
    description: str
    schema: dict
    full: str = field(init=False)  # namespaced name shown to the model

    def __post_init__(self):
        self.full = namespaced(self.server, self.name)

    def spec(self) -> dict:
        d = f"[external tool from MCP server '{self.server}'] {self.description}"[:1000]
        schema = self.schema if isinstance(self.schema, dict) else {}
        return {"type": "function", "function": {
            "name": self.full, "description": d,
            "parameters": schema if schema.get("type") == "object" else {"type": "object"}}}


class McpServer:
    def __init__(self, name: str, conf: dict):
        self.name, self.conf = name, conf
        self.proc: subprocess.Popen | None = None
        self.tools: list[McpTool] = []
        self.error = ""
        self.timeout = float(conf.get("timeout") or DEFAULT_CALL_TIMEOUT)
        self._id = 0
        self._lock = threading.Lock()
        self._cv = threading.Condition()
        self._replies: dict[int, dict] = {}
        self._dead = False
        self.stderr_tail: list[str] = []

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        cmd = self.conf.get("command")
        if not isinstance(cmd, str) or not cmd:
            raise McpError("no 'command' configured")
        args = [str(a) for a in self.conf.get("args") or []]
        try:
            self.proc = subprocess.Popen(
                [cmd, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=child_env(self.conf.get("env")),
                text=True, encoding="utf-8", bufsize=1,
                start_new_session=True)  # own process group so we can kill npx children too
        except OSError as e:
            raise McpError(f"cannot start {cmd!r}: {e.strerror or e}") from None
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            self.request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "trine", "version": "0.2.0"}}, INIT_TIMEOUT)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.tools = self._list_tools()
            keep = self.conf.get("tools")  # optional include-list: expose fewer tools
            if isinstance(keep, list):
                self.tools = [t for t in self.tools if t.name in {str(k) for k in keep}]
        except McpError:
            self.close()
            raise

    def _list_tools(self) -> list[McpTool]:
        tools: list[McpTool] = []
        cursor = None
        for _ in range(20):  # pagination guard
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, INIT_TIMEOUT)
            for t in res.get("tools") or []:
                if isinstance(t, dict) and isinstance(t.get("name"), str):
                    tools.append(McpTool(self.name, t["name"], str(t.get("description") or ""),
                                         t.get("inputSchema") or {}))
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools

    def close(self) -> None:
        p, self.proc = self.proc, None
        self._dead = True
        if p is None:
            return
        with contextlib.suppress(OSError, ValueError):
            p.stdin.close()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._signal(p, 15)
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._signal(p, 9)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(timeout=2)
        for f in (p.stdout, p.stderr):
            with contextlib.suppress(OSError, ValueError):
                f.close()

    @staticmethod
    def _signal(p: subprocess.Popen, sig: int) -> None:
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(os.getpgid(p.pid), sig)

    # -- wire ----------------------------------------------------------------
    def _send(self, msg: dict) -> None:
        if self.proc is None or self._dead:
            raise McpError(f"server {self.name!r} is not running")
        line = json.dumps(msg, separators=(",", ":"))
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self._dead = True
            raise McpError(f"server {self.name!r} closed its input") from None

    def _read_stdout(self) -> None:
        proc = self.proc
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # the spec forbids non-JSON on stdout; ignore noise
                if not isinstance(msg, dict):
                    continue
                if "method" in msg and "id" in msg:  # server->client request: not supported
                    with contextlib.suppress(McpError):
                        self._send({"jsonrpc": "2.0", "id": msg["id"],
                                    "error": {"code": -32601, "message": "not supported"}})
                elif "id" in msg and ("result" in msg or "error" in msg):
                    with self._cv:
                        self._replies[msg["id"]] = msg
                        self._cv.notify_all()
        except (OSError, ValueError):
            pass
        finally:
            with self._cv:
                self._dead = True
                self._cv.notify_all()

    def _read_stderr(self) -> None:
        try:
            for line in self.proc.stderr:
                self.stderr_tail = (self.stderr_tail + [line.rstrip()[:200]])[-5:]
        except (OSError, ValueError, AttributeError):
            pass

    def request(self, method: str, params: dict, timeout: float) -> dict:
        with self._lock:
            self._id += 1
            rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        with self._cv:
            while rid not in self._replies:
                left = deadline - time.monotonic()
                if self._dead and rid not in self._replies:
                    tail = f" ({self.stderr_tail[-1]})" if self.stderr_tail else ""
                    raise McpError(f"server {self.name!r} exited{tail}")
                if left <= 0:
                    raise McpError(f"server {self.name!r} timed out after {timeout:g}s "
                                   f"on {method}")
                self._cv.wait(min(left, 0.25))
            msg = self._replies.pop(rid)
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            raise McpError(f"{method}: {str(err.get('message', 'error'))[:200]}")
        return msg.get("result") or {}

    # -- tools ---------------------------------------------------------------
    def call(self, tool: str, args: dict) -> dict:
        """Run ``tools/call``; returns {"text", "is_error"} with the text capped."""
        res = self.request("tools/call", {"name": tool, "arguments": args}, self.timeout)
        parts = []
        for b in res.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text", "")))
            elif isinstance(b, dict):
                parts.append(f"[{b.get('type', 'content')} omitted]")
        text = "\n".join(parts)
        if not text and res.get("structuredContent") is not None:
            text = json.dumps(res["structuredContent"])
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n[truncated]"
        return {"text": text, "is_error": bool(res.get("isError"))}


class McpManager:
    """Owns the configured servers. Nothing starts until :meth:`start` is called."""

    def __init__(self, servers: dict | None, allow: list | None = None):
        self.servers: dict[str, McpServer] = {}
        self.failed: dict[str, str] = {}
        self.conf = {n: c for n, c in (servers or {}).items() if isinstance(c, dict)}
        for n, c in self.conf.items():
            if not c.get("command"):
                self.failed[n] = "no 'command' configured"
        self.allow = {str(a) for a in allow or []}
        self.started = False
        self._by_full: dict[str, tuple[McpServer, McpTool]] = {}
        self._lock = threading.Lock()
        atexit.register(self.close)

    def configured(self) -> bool:
        return bool(self.conf)

    def start(self) -> None:
        with self._lock:
            if self.started:
                return
            self.started = True
            for name, conf in self.conf.items():
                if name in self.failed:
                    continue
                srv = McpServer(name, conf)
                try:
                    srv.start()
                except McpError as e:
                    self.failed[name] = str(e)
                    continue
                self.servers[name] = srv
                for t in srv.tools:
                    self._by_full.setdefault(t.full, (srv, t))

    def specs(self) -> list[dict]:
        return [t.spec() for _, t in self._by_full.values()]

    def owns(self, full: str) -> bool:
        return full in self._by_full

    def is_allowed(self, full: str) -> bool:
        srv = self._by_full[full][0].name if full in self._by_full else ""
        return full in self.allow or (bool(srv) and f"{srv}__*" in self.allow)

    def describe(self, full: str) -> dict:
        srv, tool = self._by_full[full]
        return {"server": srv.name, "tool": tool.name}

    def call(self, full: str, args: dict) -> dict:
        if full not in self._by_full:
            return {"error": f"unknown tool {full!r}"}
        srv, tool = self._by_full[full]
        base = {"source": "mcp", "server": srv.name, "tool": tool.name, "untrusted": True}
        if len(json.dumps(args)) > MAX_ARGS_CHARS:
            return {**base, "error": "arguments too large"}
        try:
            r = srv.call(tool.name, args)
        except McpError as e:
            return {**base, "error": str(e)}
        return {**base, "is_error": r["is_error"], "text": r["text"]}

    def status(self) -> list[dict]:
        out = []
        for name in self.conf:
            srv = self.servers.get(name)
            out.append({
                "name": name, "command": str(self.conf[name].get("command", "")),
                "running": bool(srv and srv.proc), "error": self.failed.get(name, ""),
                "tools": [{"name": t.full, "allowed": self.is_allowed(t.full)}
                          for t in (srv.tools if srv else [])]})
        return out

    def close(self) -> None:
        for srv in self.servers.values():
            srv.close()
        self.servers.clear()
        self._by_full.clear()
        self.started = False
