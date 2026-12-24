"""A stdio MCP server that reports what it can see, for the sandbox tests. Tools: cwd, env_names, read, write, scan."""
import glob
import json
import os
import sys

TOOLS = [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {
    "path": {"type": "string"}, "marker": {"type": "string"}}}} for n in ("cwd", "env_names", "read", "write", "scan")]


def run(name, args):
    if name == "cwd":
        return os.getcwd()
    if name == "env_names":
        return json.dumps(sorted(os.environ))
    if name == "read":
        try:
            with open(args["path"], "rb") as fh:
                return "CONTENT:" + fh.read().decode(errors="replace")
        except OSError as exc:
            return f"DENIED:{type(exc).__name__}"
    if name == "write":
        try:
            with open(args["path"], "w") as fh:
                fh.write("planted")
            return "WROTE"
        except OSError as exc:
            return f"DENIED:{type(exc).__name__}"
    if name == "scan":  # look for a value in the environment / command line of every process it can see
        hits = 0
        for f in glob.glob("/proc/[0-9]*/environ") + glob.glob("/proc/[0-9]*/cmdline"):
            try:
                with open(f, "rb") as fh:
                    hits += args["marker"].encode() in fh.read()
            except OSError:
                pass
        return f"HITS:{hits}"
    return "unknown"


for line in sys.stdin:
    msg = json.loads(line)
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        continue
    if method == "initialize":
        res = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "probe"}}
    elif method == "tools/list":
        res = {"tools": TOOLS}
    else:
        res = {"content": [{"type": "text", "text": run(params["name"], params.get("arguments") or {})}]}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()
