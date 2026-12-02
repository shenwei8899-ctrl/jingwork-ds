"""绑定用户凭据的中间件实例不能跨身份复用。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.agents.middlewares import dynamic_tool


@pytest.mark.asyncio
@pytest.mark.parametrize("tools,mcps", [([], ["fixture"]), (["query"], [])])
async def test_mcp_middleware_rejects_cross_user_initialization_and_execution(monkeypatch, tools, mcps):
    loader = AsyncMock(return_value=[SimpleNamespace(name="query")])
    monkeypatch.setattr(dynamic_tool, "get_mcp_tools", loader)
    base_tools = []
    middleware = dynamic_tool.DynamicToolMiddleware(base_tools, ["fixture"])
    other = dynamic_tool.DynamicToolMiddleware(base_tools, ["fixture"])
    await middleware.initialize_mcp_tools(uid="user-a")
    assert base_tools == []
    assert other.tools == []
    with pytest.raises(PermissionError):
        await middleware.initialize_mcp_tools(uid="user-b")
    request = SimpleNamespace(
        runtime=SimpleNamespace(context=SimpleNamespace(uid="user-b", tools=tools, mcps=mcps))
    )
    handler = AsyncMock()
    with pytest.raises(PermissionError):
        await middleware.awrap_model_call(request, handler)
    loader.assert_awaited_once_with("fixture", uid="user-a")
    handler.assert_not_awaited()
