"""Pass failures the caller can fix on to the model.

The MCP SDK shows the model only ``Error executing tool <name>`` for any
exception that is not a ``ToolError``. A wrong endpoint, a refused write, or
a 400 from Nautobot is something the model can correct, so those are raised
again as ``ToolError`` with their message. Anything else stays masked.
"""

from __future__ import annotations

import functools
import inspect
from typing import TYPE_CHECKING, Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp.server.mcpserver import MCPServer

# Nautobot's validation errors are short JSON. An HTML error page is not.
MAX_BODY_CHARS = 1000


def describe_http_error(exc: httpx.HTTPStatusError) -> str:
    """Status, method, path and the response body, without the host."""
    response = exc.response
    request = exc.request
    message = (
        f"Nautobot returned HTTP {response.status_code} for "
        f"{request.method} {request.url.path}"
    )
    try:
        body = response.text.strip()
    except httpx.ResponseNotRead:
        body = ""
    if len(body) > MAX_BODY_CHARS:
        body = f"{body[:MAX_BODY_CHARS]}... (truncated)"
    return f"{message}: {body}" if body else message


def as_tool_error(exc: Exception) -> ToolError | None:
    """The ToolError to raise for exc, or None when exc should stay masked."""
    if isinstance(exc, httpx.HTTPStatusError):
        return ToolError(describe_http_error(exc))
    if isinstance(exc, (ValueError, PermissionError)):
        return ToolError(str(exc))
    return None


def report_tool_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a tool function so its expected failures reach the model."""
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:
                tool_error = as_tool_error(exc)
                if tool_error is None:
                    raise
                raise tool_error from exc

        return async_wrapper

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            tool_error = as_tool_error(exc)
            if tool_error is None:
                raise
            raise tool_error from exc

    return wrapper


class ToolErrorReporting:
    """Stands in for the server while tools register.

    ``tool()`` wraps each function with :func:`report_tool_errors`. Every
    other attribute is the server's own.
    """

    def __init__(self, mcp: MCPServer) -> None:
        self._mcp = mcp

    def tool(self, *args: Any, **kwargs: Any) -> Callable[[Callable[..., Any]], Any]:
        decorator = self._mcp.tool(*args, **kwargs)

        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            decorator(report_tool_errors(fn))
            return fn

        return register

    def __getattr__(self, name: str) -> Any:
        return getattr(self._mcp, name)
