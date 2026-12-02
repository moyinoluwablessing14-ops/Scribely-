"""Check a deployed server: python smoke_test.py https://your-site.onrender.com [token]"""
import json, sys, urllib.request

base = sys.argv[1].rstrip("/") + "/mcp"
token = sys.argv[2] if len(sys.argv) > 2 else None


def rpc(method, params=None, id=1):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        h["Authorization"] = "Bearer " + token
    body = json.dumps({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}).encode()
    with urllib.request.urlopen(urllib.request.Request(base, body, h), timeout=60) as r:
        return r.read().decode()


init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}
print("initialize:", rpc("initialize", init)[:200])
print("tools:", [t["name"] for t in json.loads(rpc("tools/list", id=2))["result"]["tools"]])
print("list_transcripts:", rpc("tools/call", {"name": "list_transcripts", "arguments": {}}, 3)[:400])
