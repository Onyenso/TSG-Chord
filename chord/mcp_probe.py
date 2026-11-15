"""
The identity probe. Kept in the repo as evidence for the field notes
(docs/field-notes.md), but it is not mounted: config/asgi.py serves chord/mcp_server.py instead, so this
tool can't be called in the running app.

Before writing the real tools we needed to know whether Chord tells an MCP
tool who is calling, for example a customer, phone number or conversation
id. If it did, check_watch and cancel_watch could find a customer's
watches without asking for anything. So this server had a single tool that
saved every header and every piece of call metadata Chord sent into a
ProbeLog row, and we called it from two different chats, twice each.

The answer was no. Chord sent _meta as null, and the MCP session id was
the same across different chats, so nothing told one customer apart from
another. That is why the real tools ask for the watch code plus the email
the watch was created with.

To run it again, mount this module's `mcp` in config/asgi.py in place of
chord.mcp_server's and run under uvicorn. Streamable HTTP is an ASGI app,
so `manage.py runserver` can't serve it.
"""
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context

from chord.models import ProbeLog

mcp = MCPServer("slot-watch-probe")


def _jsonable(value):
    """
    Turns whatever the MCP library hands us into something a JSONField can
    store. Pydantic models (the MCP request objects) are dumped to dicts,
    mappings become plain dicts, and anything else is stored as its string
    form, so an unexpected type is still recorded instead of crashing.
    """
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    try:
        return dict(value)
    except (TypeError, ValueError):
        return str(value)


# This tool is async, unlike the real tools, so it uses Django's async ORM
# method acreate() instead of create(). The real tools are sync on purpose;
# see chord/mcp_server.py.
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
