"""
chord/auth.py

Bearer token check for the MCP endpoint.

This authenticates Chord, not customers. Chord calls our /mcp endpoint
server to server, and when the MCP server is registered in Chord with
bearer auth, Chord sends "Authorization: Bearer <MCP_AUTH_TOKEN>" on every
call. Customers never see or send this token. They prove a watch is
theirs with the watch code plus their email, which the tools check
themselves (see WatchService.get_watch).

Why /mcp needs this at all: it is reachable on a public URL (ngrok
locally, the deployed domain later). Without a token, anyone who found
that URL could call the tools directly, outside Chord, to create watches,
make us send email through our Brevo sender, or try watch codes in bulk.
"""
import hmac

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


class BearerTokenMiddleware:
    """
    Plain ASGI middleware that wraps the whole app built in config/asgi.py.

    Requests whose path starts with `path_prefix` (the MCP endpoint, /mcp)
    must carry `Authorization: Bearer <token>`, or they get a 401 and never
    reach the MCP server. Every other path, meaning Django (admin and the
    cancel links in emails), passes straight through, because those have
    their own protection: admin has Django login, and a cancel link carries
    its own signed token.
    """

    def __init__(self, app, token: str, path_prefix: str = "/mcp"):
        self.app = app
        # Built once as bytes, because hmac.compare_digest below needs both
        # sides to be the same type.
        self.expected = f"Bearer {token}".encode()
        self.path_prefix = path_prefix

    async def __call__(self, scope, receive, send):
        # Only HTTP requests are checked. ASGI also sends "lifespan" events
        # (server startup and shutdown) through this same function; those
        # have no path or headers and must pass through, or the MCP session
        # manager would never start.
        if scope["type"] == "http" and scope["path"].startswith(self.path_prefix):
            supplied = Headers(scope=scope).get("authorization", "").encode()
            # compare_digest takes the same time whether the first character
            # or the last one is wrong. A plain == stops at the first
            # difference, and someone timing many requests could use that to
            # work the token out one character at a time.
            if not hmac.compare_digest(supplied, self.expected):
                # WWW-Authenticate tells the client which auth scheme we
                # expect, which is the standard way to answer a 401.
                response = JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"}
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
