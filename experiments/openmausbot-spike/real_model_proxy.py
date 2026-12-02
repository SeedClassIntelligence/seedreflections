"""Bounded local OpenAI-compatible proxy for one synthetic Claude agent proof.

Only this process receives ANTHROPIC_API_KEY. The agent runner receives a
loopback URL and a dummy credential. This is a test harness, not a product
credential service.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "claude-haiku-4-5-20251001"
MAX_CALLS = 8
MAX_BODY = 250_000
calls = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_json(self, status, value):
        payload = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_json(404, {"error": "not found"})
        self.send_json(200, {"object": "list", "data": [{"id": "real-proof", "object": "model"}]})

    def do_POST(self):
        global calls
        if self.path != "/v1/chat/completions":
            return self.send_json(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length", "0"))
        if length < 1 or length > MAX_BODY:
            return self.send_json(413, {"error": "proof request too large"})
        if calls >= MAX_CALLS:
            return self.send_json(429, {"error": "proof call limit reached"})
        body = json.loads(self.rfile.read(length))
        # The runner requests streaming; its OpenAI-compatible driver also
        # accepts an application/json completion. Buffer upstream so this
        # short proof cannot keep a long-running stream open.
        body["stream"] = False
        # Only source retrieval and tool discovery are needed for this journey.
        allowed = ("agents_find_tool", "seedreflections_search_archive", "seedreflections_read_conversation")
        body["tools"] = [t for t in body.get("tools", []) if t.get("function", {}).get("name") in allowed]
        body["model"] = MODEL
        body["max_tokens"] = min(int(body.get("max_tokens") or 700), 700)
        body.pop("temperature", None)
        body.pop("top_p", None)
        calls += 1
        request = urllib.request.Request(
            "https://api.anthropic.com/v1/chat/completions",
            data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + os.environ["ANTHROPIC_API_KEY"],
                     "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                result = json.load(response)
            self.send_json(200, result)
        except urllib.error.HTTPError as exc:
            # Do not return provider response bodies or the credential to the runner.
            self.send_json(502, {"error": {"message": f"Claude API returned HTTP {exc.code}",
                                           "type": "proof_provider_error"}})
        except (urllib.error.URLError, TimeoutError) as exc:
            self.send_json(502, {"error": {"message": f"Claude API connection failed ({type(exc).__name__})",
                                           "type": "proof_provider_error"}})


if __name__ == "__main__":
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is absent")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_port, flush=True)
    server.serve_forever()
