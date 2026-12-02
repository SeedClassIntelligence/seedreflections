import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scoped_mcp_proxy import make_server


class Upstream(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.calls.append(body)
        method = body.get("method")
        if method == "tools/list":
            value = {"tools": [
                {"name": "search_archive", "annotations": {"readOnlyHint": True}},
                {"name": "read_conversation", "annotations": {"readOnlyHint": True}},
                {"name": "future_write", "annotations": {"readOnlyHint": False}},
            ]}
        elif method == "tools/call":
            value = {"content": [{"type": "text", "text": body["params"]["arguments"]["conversation_id"]}]}
        else:
            value = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "upstream"}}
        data = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": value}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ScopedProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        cls.proxy = make_server(f"http://127.0.0.1:{cls.upstream.server_port}/mcp",
                                "workspace-wide-token", "p" * 32, ["selected"])
        cls.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (cls.upstream, cls.proxy)]
        for thread in cls.threads:
            thread.start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.proxy, cls.upstream):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join()

    def setUp(self):
        Upstream.calls.clear()

    def rpc(self, method, params=None, token="p" * 32, origin=None):
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(f"http://127.0.0.1:{self.proxy.server_port}/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode(),
            headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    def test_lists_only_selected_read_tool(self):
        self.assertEqual([tool["name"] for tool in self.rpc("tools/list")["result"]["tools"]],
                         ["read_conversation"])

    def test_wrong_id_and_other_tools_never_reach_upstream(self):
        for args in ({"conversation_id": "other"}, {"conversation_id": ["selected"]},
                     {"conversation_id": "selected", "workspace_id": "other"}):
            self.assertIn("error", self.rpc("tools/call", {"name": "read_conversation", "arguments": args}))
        self.assertIn("error", self.rpc("tools/call", {"name": "future_write", "arguments": {}}))
        self.assertEqual(Upstream.calls, [])
        result = self.rpc("tools/call", {"name": "read_conversation",
                                            "arguments": {"conversation_id": "selected"}})
        self.assertEqual(result["result"]["content"][0]["text"], "selected")
        self.assertEqual(len(Upstream.calls), 1)

    def test_proxy_bearer_and_browser_origin_are_refused(self):
        for kwargs in ({"token": "wrong"}, {"origin": "http://example.com"}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.rpc("tools/list", **kwargs)
            self.assertIn(error.exception.code, (401, 403))
            error.exception.close()
        self.assertEqual(Upstream.calls, [])

    def test_https_upstream_must_match_configured_origin(self):
        good=make_server("https://seedreflections.com/mcp","upstream","p"*32,["selected"],
                         "https://seedreflections.com")
        good.server_close()
        for url in ("http://seedreflections.com/mcp", "https://evil.example/mcp",
                    "https://seedreflections.com@evil.example/mcp", "https://seedreflections.com/other"):
            with self.assertRaises(ValueError):
                make_server(url,"upstream","p"*32,["selected"],"https://seedreflections.com")


if __name__ == "__main__":
    unittest.main()
