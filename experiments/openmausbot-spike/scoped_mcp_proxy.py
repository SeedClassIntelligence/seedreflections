"""Loopback-only listener, selected-conversation MCP proxy for a local agent.

The SeedReflections workspace-wide bearer stays in this process. The runner
receives only a separate proxy bearer and can call read_conversation for IDs
selected by the person. No search, findings, ideas, or write tool is exposed.
"""
import hmac
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 64 * 1024


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_json(self, status, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def error(self, request_id, code, message):
        self.send_json(200, {"jsonrpc": "2.0", "id": request_id,
                             "error": {"code": code, "message": message}})

    def do_POST(self):
        if self.path != "/mcp" or self.headers.get("Origin"):
            return self.send_json(403, {"error": "Local MCP only"})
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, "Bearer " + self.server.proxy_token):
            return self.send_json(401, {"error": "Proxy grant required"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length < 1 or length > MAX_BODY:
            return self.send_json(413, {"error": "Invalid request size"})
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            return self.error(None, -32700, "Parse error")
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            return self.error(None, -32600, "One JSON-RPC request is required")
        if "id" not in payload:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        request_id, method = payload["id"], payload.get("method")
        if method == "ping":
            return self.send_json(200, {"jsonrpc": "2.0", "id": request_id, "result": {}})
        if method not in ("initialize", "tools/list", "tools/call"):
            return self.error(request_id, -32601, "Method not found")
        if method == "tools/call":
            params = payload.get("params")
            if not isinstance(params, dict) or params.get("name") != "read_conversation":
                return self.error(request_id, -32602, "Tool not permitted")
            args = params.get("arguments")
            if (not isinstance(args, dict) or "conversation_id" not in args or
                    set(args) - {"conversation_id", "start", "count"} or
                    not isinstance(args["conversation_id"], str) or
                    args["conversation_id"] not in self.server.allowed_ids or
                    any(type(args[key]) is not int or args[key] < 0 or args[key] > 100000
                        for key in ("start", "count") if key in args)):
                return self.error(request_id, -32602, "Conversation not in selected scope")
        request = urllib.request.Request(
            self.server.upstream_url, data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.server.upstream_token,
                     "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                reply = json.load(response)
        except (urllib.error.HTTPError, urllib.error.URLError, ValueError):
            return self.error(request_id, -32603, "Selected source is unavailable")
        if method == "tools/list":
            tools = reply.get("result", {}).get("tools", [])
            selected = [tool for tool in tools if tool.get("name") == "read_conversation" and
                        tool.get("annotations", {}).get("readOnlyHint") is True]
            if len(selected) != 1:
                return self.error(request_id, -32603, "Read-only source tool unavailable")
            reply["result"] = {"tools": selected}
        elif method == "initialize" and isinstance(reply.get("result"), dict):
            reply["result"]["serverInfo"] = {"name": "seedreflections-selected-source", "version": "1.0"}
            reply["result"]["instructions"] = "Read only the conversation selected in SeedReflections. Other workspace content is unavailable."
        return self.send_json(200, reply)


def make_server(upstream_url, upstream_token, proxy_token, allowed_ids, allowed_https_origin=None):
    parsed = urllib.parse.urlsplit(upstream_url)
    secure_origin = urllib.parse.urlsplit(allowed_https_origin) if allowed_https_origin else None
    secure_ok = (secure_origin is not None and secure_origin.scheme == "https" and
                 secure_origin.hostname and secure_origin.path in ("", "/") and
                 not any((secure_origin.username, secure_origin.password, secure_origin.query, secure_origin.fragment)) and
                 parsed.scheme == "https" and parsed.netloc == secure_origin.netloc)
    local_ok = parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
    if (not (local_ok or secure_ok) or parsed.path != "/mcp" or
            parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Upstream must be loopback HTTP or the configured HTTPS SeedReflections origin")
    if not upstream_token or len(proxy_token) < 32 or not isinstance(allowed_ids, (list, tuple, set)) or not allowed_ids or not all(
            isinstance(value, str) and value and len(value) <= 200 for value in allowed_ids):
        raise ValueError("A bearer and selected conversation IDs are required")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.upstream_url = upstream_url
    server.upstream_token = upstream_token
    server.proxy_token = proxy_token
    server.allowed_ids = frozenset(allowed_ids)
    return server


if __name__ == "__main__":
    server = make_server(os.environ["SEED_MCP_UPSTREAM"], os.environ["SEED_MCP_BEARER"],
                         os.environ["SEED_PROXY_BEARER"], json.loads(os.environ["SEED_ALLOWED_CONVERSATION_IDS"]),
                         os.environ.get("SEED_ALLOWED_HTTPS_ORIGIN"))
    print(server.server_port, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
