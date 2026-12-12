"""A tiny MCP server over stdio for tests. Not a real server: just enough protocol.

Behaviour is chosen with FAKE_MCP_MODE (comma separated): noise, slow, crash, big, pages.
Every tools/call is appended as a JSON line to the file in FAKE_MCP_LOG, so tests can prove
whether a call reached the server.
"""

import json
import os
import sys
import time

MODES = set(filter(None, os.environ.get("FAKE_MCP_MODE", "").split(",")))
LOG = os.environ.get("FAKE_MCP_LOG")

TOOLS = [
    {"name": "echo", "description": "Echo the text back.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "env", "description": "Report whether a secret env var is visible.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "boom", "description": "Always fails.", "inputSchema": {"type": "object"}},
]


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


if "noise" in MODES:
    sys.stdout.write("this is not json, a badly behaved server\n")
    sys.stdout.flush()

for line in sys.stdin:
    msg = json.loads(line)
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "0"}}})
    elif method == "tools/list":
        cursor = (msg.get("params") or {}).get("cursor")
        if "pages" in MODES:
            if not cursor:
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[:1],
                                                              "nextCursor": "p2"}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[1:]}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        p = msg["params"]
        if LOG:
            with open(LOG, "a") as f:
                f.write(json.dumps(p) + "\n")
        if "crash" in MODES:
            os._exit(3)
        if "slow" in MODES:
            time.sleep(30)
        name, args = p["name"], p.get("arguments") or {}
        if name == "echo":
            text = args.get("text", "")
            if "big" in MODES:
                text = text + "x" * 20000
            res = {"content": [{"type": "text", "text": text}, {"type": "image", "data": "AA"}]}
        elif name == "env":
            res = {"content": [{"type": "text",
                                "text": "secret=" + str(os.environ.get("TRINE_API_KEY"))
                                + " extra=" + str(os.environ.get("EXTRA"))}]}
        else:
            res = {"content": [{"type": "text", "text": "it broke"}], "isError": True}
        send({"jsonrpc": "2.0", "id": mid, "result": res})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "nope"}})
