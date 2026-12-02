"""独立平台 fixture：通过标准 OpenAI 协议驱动真实 Worker 与文件工具，不调用生产模型。"""

import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock


class FixtureServer(ThreadingHTTPServer):
    """每次演练的请求统计只属于当前独立服务实例。"""

    def __init__(self):
        super().__init__(("0.0.0.0", 8765), Handler)
        self.stats = {
            "chat_requests": 0,
            "embedding_requests": 0,
            "user_key_used": False,
            "tools_observed": [],
        }
        self.lock = Lock()


class Handler(BaseHTTPRequestHandler):
    """标准 JSON 与 SSE 响应；不保存任何收到的 Key 或用户输入。"""

    def do_GET(self):
        if self.path == "/stats":
            with self.server.lock:
                self.json_response(self.server.stats)
            return
        self.json_response(
            {
                "data": [
                    {"id": "deployment-chat", "object": "model"},
                    {"id": "deployment-embed", "object": "model"},
                ]
            }
        )

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/embeddings"):
            inputs = body.get("input", [])
            if not isinstance(inputs, list):
                inputs = [inputs]
            with self.server.lock:
                self.server.stats["embedding_requests"] += 1
            self.json_response(
                {
                    "object": "list",
                    "data": [
                        {"object": "embedding", "index": i, "embedding": [0.1, 0.2]} for i, _value in enumerate(inputs)
                    ],
                    "model": body["model"],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                }
            )
            return
        if not self.path.endswith("/chat/completions"):
            self.json_response({"error": "unsupported fixture endpoint"}, 404)
            return
        auth = self.headers.get("Authorization", "")
        tool_names = [entry["function"]["name"] for entry in body.get("tools", [])]
        with self.server.lock:
            self.server.stats["chat_requests"] += 1
            self.server.stats["user_key_used"] = bool(
                auth.startswith("Bearer ") and auth != "Bearer fixture-provider-key"
            )
            self.server.stats["tools_observed"] = tool_names
        messages = body["messages"]
        if not any(item.get("role") == "tool" for item in messages):
            text = json.dumps(messages)
            target = re.search(r"RELEASE_ARTIFACT_PATH=(/[A-Za-z0-9_./-]+)", text)
            if not target or "write_file" not in tool_names:
                self.json_response(
                    {
                        "error": "required fixture tool or path missing",
                        "path_present": bool(target),
                        "tool_present": "write_file" in tool_names,
                    },
                    400,
                )
                return
            path = target.group(1)
            if not path.startswith("/home/gem/user-data/") or ".." in path:
                self.json_response({"error": "unexpected fixture file path"}, 400)
                return
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call-deployment-file",
                        "type": "function",
                        "function": {
                            "name": "write_file",
                            "arguments": json.dumps({"file_path": path, "content": "DEPLOYMENT_ARTIFACT_OK"}),
                        },
                    }
                ],
            }
            reason = "tool_calls"
        else:
            delta = {"role": "assistant", "content": "DEPLOYMENT_REPLAY_OK"}
            reason = "stop"
        common = {
            "id": "chatcmpl-deployment",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": body["model"],
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        chunks = [
            {
                **common,
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            },
            {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}]},
        ]
        for chunk in chunks:
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def json_response(self, payload, status=200):
        content = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_args):
        """请求路径和正文不进入日志。"""


if __name__ == "__main__":
    FixtureServer().serve_forever()
