"""Tool failures the model can fix keep their message."""

from __future__ import annotations

import httpx
import pytest
import respx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from nautobot_mcp.client import NautobotClient
from nautobot_mcp.config import NautobotMcpSettings
from nautobot_mcp.runtime import set_client, set_settings
from nautobot_mcp.tools import register_all
from nautobot_mcp.tools._errors import MAX_BODY_CHARS, ToolErrorReporting

BASE = "https://nautobot.example.com"


@pytest.fixture
async def server():
    settings = NautobotMcpSettings(
        url=BASE,
        token="0123456789abcdef0123456789abcdef01234567",
        allow_writes=False,
        plugins=("none",),
    )
    set_settings(settings)
    client = NautobotClient(settings)
    set_client(client)
    mcp = MCPServer("nautobot-mcp-test")
    register_all(mcp)
    try:
        yield mcp
    finally:
        await client.aclose()


async def test_endpoint_without_api_prefix_is_explained(server: MCPServer) -> None:
    with pytest.raises(ToolError, match=r"must start with '/api/'") as excinfo:
        await server.call_tool("rest_list", {"endpoint": "/dcim/devices/"})
    assert not isinstance(excinfo.value, UnexpectedToolError)


async def test_refused_write_is_explained(server: MCPServer) -> None:
    with pytest.raises(ToolError, match="writes are disabled") as excinfo:
        await server.call_tool(
            "rest_create", {"endpoint": "/api/dcim/devices/", "data": {"name": "r1"}}
        )
    assert not isinstance(excinfo.value, UnexpectedToolError)


@respx.mock
async def test_http_error_carries_status_and_body(server: MCPServer) -> None:
    respx.get(f"{BASE}/api/dcim/devices/").mock(
        return_value=httpx.Response(400, json={"status": ["Unknown filter value"]})
    )
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool("rest_list", {"endpoint": "/api/dcim/devices/"})
    message = str(excinfo.value)
    assert not isinstance(excinfo.value, UnexpectedToolError)
    assert "HTTP 400 for GET /api/dcim/devices/" in message
    assert "Unknown filter value" in message
    assert "nautobot.example.com" not in message


@respx.mock
async def test_long_http_body_is_truncated(server: MCPServer) -> None:
    respx.get(f"{BASE}/api/dcim/devices/").mock(
        return_value=httpx.Response(404, text="x" * (MAX_BODY_CHARS * 3))
    )
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool("rest_list", {"endpoint": "/api/dcim/devices/"})
    message = str(excinfo.value)
    assert "(truncated)" in message
    assert len(message) < MAX_BODY_CHARS + 200


async def test_unexpected_exception_stays_masked() -> None:
    mcp = MCPServer("nautobot-mcp-test")

    @ToolErrorReporting(mcp).tool()
    async def broken() -> str:
        raise RuntimeError("secret detail")

    with pytest.raises(UnexpectedToolError) as excinfo:
        await mcp.call_tool("broken", {})
    assert "secret detail" not in str(excinfo.value)


async def test_wrapped_tool_keeps_its_schema(server: MCPServer) -> None:
    tools = {tool.name: tool for tool in await server.list_tools()}
    schema = tools["rest_list"].input_schema
    assert schema["required"] == ["endpoint"]
    assert "filters" in schema["properties"]
    assert tools["rest_list"].description.startswith("List objects")
