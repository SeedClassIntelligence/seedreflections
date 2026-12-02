"""Deterministic OpenAI-compatible model for a transport-only agent-turn proof.

It can ask SeedReflections MCP to search and read a fixture conversation, but
is not a real model and must never be counted as model-assisted reasoning.
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path.rstrip("/") != "/v1/models":
            self.send_error(404)
            return
        self.send_json({"object": "list", "data": [{"id": "fixture-model", "object": "model"}]})

    def do_POST(self):
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        messages = body.get("messages", [])
        tools = {tool.get("function", {}).get("name", ""): tool for tool in body.get("tools", [])}
        if os.environ.get("SEED_PROOF_TOOL_NAMES"):
            with open(os.environ["SEED_PROOF_TOOL_NAMES"], "w", encoding="utf-8") as out:
                json.dump(sorted(tools), out)
        if any(item.get("role") == "user" and "approval handoff proof" in str(item.get("content", ""))
               for item in messages):
            message = self.tool_call("ask_user", {"questions": [{"question": "Approve this proposed action?",
                "options": [{"label": "Approve"}, {"label": "Decline"}]}]}, "approval-question-1")
            self.send_completion(message)
            return
        search_name = next((name for name in tools if name.endswith("search_archive")), None)
        read_name = next((name for name in tools if name.endswith("read_conversation")), None)
        selected_id = os.environ.get("SEED_SELECTED_CONVERSATION_ID")
        tool_results = [m for m in messages if m.get("role") == "tool"]
        called = [call.get("function", {}).get("name") for item in messages
                  if item.get("role") == "assistant" for call in item.get("tool_calls", [])]
        if not search_name and not (selected_id and read_name) and ("agents_find_tool" in tools or "agents_list_models" in tools):
            if len(tool_results) >= 4:
                message = {"role": "assistant", "content": "SeedReflections tools were not available in this turn."}
            else:
                time.sleep(2)
                if "agents_find_tool" in tools:
                    message = self.tool_call("agents_find_tool", {"query": "SeedReflections source archive tools"}, f"find-{len(messages)}")
                else:
                    message = self.tool_call("agents_list_models", {}, f"models-{len(messages)}")
        elif selected_id and read_name and not any(name and name.endswith("read_conversation") for name in called):
            message = self.tool_call(read_name, {"conversation_id": selected_id}, f"read-selected-{len(messages)}")
        elif search_name and not any(name and name.endswith("search_archive") for name in called):
            message = self.tool_call(search_name, {"query": "restore"}, f"search-direct-{len(messages)}")
        elif read_name and not any(name and name.endswith("read_conversation") for name in called):
            source_id = self.source_id(tool_results[-1].get("content", ""))
            if source_id:
                message = self.tool_call(read_name, {"conversation_id": source_id}, f"read-direct-{len(messages)}")
            else:
                message = {"role": "assistant", "content": "I could not identify the source conversation."}
        else:
            evidence = self.conversation_evidence(tool_results[-1].get("content", "")) if tool_results else None
            message = {"role": "assistant", "content": evidence or "I could not read the source passage."}
        self.send_completion(message)

    def send_completion(self, message):
        self.send_json({"id": "chatcmpl-fixture", "object": "chat.completion", "created": 1,
                        "model": "fixture-model", "choices": [{"index": 0, "message": message,
                        "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}})

    @staticmethod
    def tool_call(name, arguments, call_id):
        return {"role": "assistant", "content": None, "tool_calls": [{"id": call_id,
                "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    @staticmethod
    def unpack(value):
        for _ in range(8):
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                    continue
                except ValueError:
                    return value
            if isinstance(value, dict) and isinstance(value.get("result"), str):
                value = value["result"]
                continue
            if isinstance(value, dict) and isinstance(value.get("content"), list):
                value = value["content"][0]["text"]
                continue
            break
        return value

    @classmethod
    def source_id(cls, value):
        result = cls.unpack(value)
        if isinstance(result, list) and result and isinstance(result[0], dict):
            return result[0].get("conversation_id")
        return None

    @classmethod
    def conversation_evidence(cls, value):
        result = cls.unpack(value)
        if not isinstance(result, dict):
            return None
        title = result.get("title")
        messages = result.get("messages", [])
        source = next((m for m in messages if "rehearse a restore" in m.get("text", "")), None)
        if not title or source is None:
            return None
        return f"Draft plan: {source['text']}\nQuote: {source['text']}\nSource: {title}, message {source['message']}."

    def send_json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 0), Handler)
    print(server.server_port, flush=True)
    server.serve_forever()
