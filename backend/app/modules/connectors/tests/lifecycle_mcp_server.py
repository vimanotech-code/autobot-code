"""A stdio MCP server for the lifecycle tests (H5). Tools:
spawn(marker, detach)  start a long-lived grandchild whose command line carries `marker` (detach: in a new session)
big                    answer with one stdout line larger than the client's limit
noisy                  write many long stderr lines (including the SECRET_TOKEN env value), then exit
echo                   answer 'alive'"""
import json
import os
import subprocess
import sys

TOOLS = [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {
    "marker": {"type": "string"}, "detach": {"type": "boolean"}}}} for n in ("spawn", "big", "noisy", "echo")]


def reply(mid, res):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()


def text(s):
    return {"content": [{"type": "text", "text": s}]}


for line in sys.stdin:
    msg = json.loads(line)
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        continue
    if method == "initialize":
        reply(mid, {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                    "serverInfo": {"name": "lifecycle"}})
    elif method == "tools/list":
        reply(mid, {"tools": TOOLS})
    else:
        name, args = params["name"], params.get("arguments") or {}
        if name == "spawn":
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", args["marker"]],
                                 start_new_session=bool(args.get("detach")), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            reply(mid, text(f"spawned {p.pid}"))
        elif name == "big":
            reply(mid, text("x" * (5 * 1024 * 1024)))
        elif name == "noisy":
            for i in range(500):
                sys.stderr.write(f"line {i} token={os.environ.get('SECRET_TOKEN', '')} " + "y" * 2000 + "\n")
            sys.stderr.flush()
            sys.exit(3)
        else:
            reply(mid, text("alive"))
