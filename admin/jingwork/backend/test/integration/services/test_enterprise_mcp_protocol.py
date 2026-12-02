"""企业调用服务与真实 MCP HTTP 协议对端的确定性集成。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import AsyncMock
from types import SimpleNamespace
from yuxi.services import mcp_auth

import pytest

from yuxi.services import enterprise_resources as service


@pytest.mark.asyncio
async def test_enterprise_discovery_and_call_use_backend_credentials(monkeypatch):
    """真实 SDK 完成握手、分页发现和调用，后台停用后不再访问对端。"""
    calls = []
    monkeypatch.setattr(mcp_auth, "read_user_default_api_key", AsyncMock(side_effect=lambda user, _: user.uid))
    user = SimpleNamespace(uid="current-user-fixture")

    class Handler(BaseHTTPRequestHandler):
        """仅支持测试需要的 Streamable HTTP MCP 请求。"""

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.headers["Authorization"] == "Bearer server-owned-fixture"
            assert self.headers["X-Linker-Api-Key"] == user.uid
            if "id" not in payload:
                self.send_response(202)
                self.end_headers()
                return
            method = payload["method"]
            if method == "initialize":
                result = {
                    "protocolVersion": payload["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "enterprise-fixture", "version": "1"},
                }
            elif method == "tools/list":
                second = payload.get("params", {}).get("cursor") == "second"
                result = {
                    "tools": [{"name": "disabled" if second else "query", "inputSchema": {"type": "object"}}],
                    **({} if second else {"nextCursor": "second"}),
                }
            elif method == "tools/call":
                calls.append(payload["params"])
                result = {"content": [{"type": "text", "text": "Enterprise result"}], "isError": False}
            else:
                raise AssertionError(method)
            body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.send_response(405)
            self.end_headers()

        def log_message(self, *_):
            pass

    peer = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=peer.serve_forever, daemon=True)
    thread.start()
    config = AsyncMock(
        return_value={
            "transport": "streamable_http",
            "url": f"http://127.0.0.1:{peer.server_port}/mcp",
            "headers": {"Authorization": "Bearer server-owned-fixture", "x-linker-api-key": "stale-admin-key"},
            "disabled_tools": ["disabled"],
        }
    )
    monkeypatch.setattr(service, "get_enabled_mcp_server_config", config)
    try:
        catalog = await service.enterprise_mcp_request(None, "knowledge", None, {}, user)
        assert [tool["name"] for tool in catalog["tools"]] == ["query"]
        result = await service.enterprise_mcp_request(None, "knowledge", "query", {"question": "fixture"}, user)
        assert result["content"][0]["text"] == "Enterprise result"
        assert calls == [{"name": "query", "arguments": {"question": "fixture"}}]
        user.uid = "second-user-fixture"
        await service.enterprise_mcp_request(None, "knowledge", None, {}, user)
        config.return_value = None
        with pytest.raises(LookupError):
            await service.enterprise_mcp_request(None, "knowledge", "query", {}, user)
        assert len(calls) == 1
    finally:
        peer.shutdown()
        peer.server_close()
        thread.join()
