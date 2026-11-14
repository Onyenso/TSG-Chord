"""
The MCP server Chord calls. It exposes the four tools the Slot (demo)
teammate in Chord uses: search_stock, create_watch, check_watch and
cancel_watch. config/asgi.py mounts it at /mcp, behind the bearer token
check in chord/auth.py.

How the pieces fit: Chord runs the WhatsApp conversation and the model
that reads what the customer types. The Slot skill in Chord tells the
model how to behave and when to call these tools. Each tool here is a thin
wrapper: it turns the tool arguments into a call on WatchService
(watches/services.py), where the real logic lives, and returns a small
dict for the model to phrase as a reply.

The docstring of each tool function is not just documentation. The MCP
library sends it to Chord as the tool's description, and Chord's model
reads it to decide when to call the tool and what to tell the customer.
That is why those docstrings are written as instructions to the agent.

User Identification: Chord passes no customer or thread identity to tools. The
identity probe (chord/mcp_probe.py) showed _meta arriving as null and the
MCP session id being shared across different chats. So check_watch and
cancel_watch need the watch code AND the email the watch was created
with, and both must match.

Why the tools are plain (sync) functions: the MCP library (mcp 2.3.0)
runs a sync tool in a worker thread (anyio.to_thread.run_sync) instead of
on the event loop. Django's ORM is synchronous and raises an error if it
is called directly from async code, but it is safe to call from a worker
thread. Writing the tools as sync functions lets them call WatchService
directly, with no sync_to_async wrappers.

This must run under ASGI (uvicorn). See config/asgi.py.
"""
from decimal import Decimal

from django.db import close_old_connections
from mcp.server.mcpserver import MCPServer

from watches.services import WatchError, WatchService

mcp = MCPServer("slot-watch")


NOT_FOUND = "No watch matches that code and email. Ask the customer to check both."
# Added to results that show stock, so the agent keeps reminding the
# customer this is a demo with invented data and not the real Slot store.
DEMO_NOTE = "Demo store: stock and prices are invented and not affiliated with Slot Systems Limited."


@mcp.tool()
def search_stock(
    category: str = "",
    brand: str = "",
    min_ram_gb: int | None = None,
    min_storage_gb: int | None = None,
    max_price_naira: int | None = None,
) -> dict:
    """
    Search devices currently in stock. Leave out any filter the customer
    didn't mention. category is 'phone' or 'laptop'; leave it empty for any
    device. Always set it when the customer asked for a phone or a laptop,
    otherwise results mix the two. brand is the manufacturer (Apple, not
    iPhone). Returns up to 5 matches, cheapest first, with prices in naira.
    An empty list means nothing in stock fits right now: offer to set up a
    watch.
    """
    close_old_connections()
    
    try:
        items = WatchService.search_stock(
            category=category,
            brand=brand,
            min_ram_gb=min_ram_gb,
            min_storage_gb=min_storage_gb,
            max_price=Decimal(max_price_naira) if max_price_naira is not None else None,
        )
    except WatchError as exc:
        return {"error": str(exc)}
    return {"results": [WatchService.describe_item(item) for item in items], "note": DEMO_NOTE}


@mcp.tool()
def create_watch(
    email: str,
    max_price_naira: int,
    category: str = "",
    brand: str = "",
    min_ram_gb: int | None = None,
    min_storage_gb: int | None = None,
) -> dict:
    """
    Create a price/stock watch: we email the customer when a device meeting
    these criteria is in stock at or below max_price_naira. category is
    'phone' or 'laptop'; leave it empty for any device. Only call after
    the customer has confirmed the criteria and given their email. Watches
    last 30 days. Tell the customer their watch code and that it is also in
    their confirmation email; they need the code and email to check or cancel.
    `available_now` lists devices that already match. Show those in chat;
    they will not be emailed.
    """
    close_old_connections()
    try:
        watch, matches = WatchService.create_watch(
            email=email,
            max_price=Decimal(max_price_naira),
            category=category,
            brand=brand,
            min_ram_gb=min_ram_gb,
            min_storage_gb=min_storage_gb,
        )
    except WatchError as exc:
        return {"error": str(exc)}

    # The confirmation email is sent in the background, so at this point
    # we only know it has been handed off, not that it arrived. Hence
    # "Sending to" rather than "Sent to".
    return {
        **WatchService.describe_watch(watch),
        "confirmation_email": f"Sending to {watch.email}",
        "available_now": [WatchService.describe_item(item) for item in matches],
        "note": DEMO_NOTE,
    }


@mcp.tool()
def check_watch(watch_code: str, email: str) -> dict:
    """
    Status of a watch and its latest alerts. Use when the customer asks for
    updates on a watch. Needs the watch code and the email it was created
    with. `alerts` lists devices we found and emailed about, with current
    price and whether each is still in stock.
    """
    close_old_connections()

    watch = WatchService.get_watch(watch_code, email)
    if watch is None:
        return {"error": NOT_FOUND}
    return WatchService.describe_watch(watch)


@mcp.tool()
def cancel_watch(watch_code: str, email: str) -> dict:
    """
    Cancel a watch so no more alerts are sent. Needs the watch code and the
    email it was created with. Confirm with the customer before calling.
    """
    close_old_connections()
    watch = WatchService.get_watch(watch_code, email)
    if watch is None:
        return {"error": NOT_FOUND}

    # cancel_watch returns False if the watch was already cancelled or
    # expired, so the reply can tell the customer which, instead of
    # claiming we just cancelled it.
    cancelled = WatchService.cancel_watch(watch)
    return {
        "watch_code": watch.code,
        "cancelled": cancelled,
        "status": watch.get_status_display(),
        "message": "Cancelled." if cancelled else f"This watch was already {watch.get_status_display().lower()}.",
    }
