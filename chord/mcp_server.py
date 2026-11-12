"""
chord/mcp_server.py

Diagnostic-only MCP server. One tool: record every header and piece of
call metadata Chord sends, so we can tell whether anything caller-stable
(e.g. a partner/conversation id) comes through per conversation. This is
NOT the real search_stock/create_watch/check_watch/cancel_watch set -
those depend on what this answers.

Must run under ASGI (uvicorn/daphne), not `manage.py runserver` -
streamable HTTP needs it. See config/asgi.py for how this is mounted.
"""
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context

from chord.models import ProbeLog

mcp = MCPServer("slot-watch-probe")


def _jsonable(value):
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    try:
        return dict(value)
    except (TypeError, ValueError):
        return str(value)


@mcp.tool()
async def probe_caller_context(ctx: Context, note: str = "") -> str:
    """Diagnostic: record what Chord sends with this call."""
    rc = ctx.request_context
    headers = dict(rc.request.headers) if rc.request is not None else {}
    meta = {
        "_meta": _jsonable(rc.meta),
        "params": _jsonable(rc.params),
        "request_id": str(rc.request_id),
        "protocol_version": rc.protocol_version,
    }
    await ProbeLog.objects.acreate(headers=headers, meta=meta, note=note)
    return "Logged."
