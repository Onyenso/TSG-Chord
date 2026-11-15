"""
Tests for the chord app: the MCP tools in chord/mcp_server.py and the
bearer token check in chord/auth.py.

The tools are called as plain functions. @mcp.tool() registers a function
with the MCP server and hands the same function back, so calling it here
runs exactly what a call from Chord runs, minus the HTTP transport.

Each tool starts with close_old_connections(), which is right on a worker
thread but would close the connection TestCase has wrapped in a
transaction. So it is patched out for these tests.
"""
import asyncio
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

import notifications.email_backends.factory as email_factory
from chord import mcp_server
from chord.auth import BearerTokenMiddleware
from watches.models import Category, Watch


@override_settings(EMAIL_BACKEND_NAME="console")
class MCPToolTests(TestCase):
    """What the agent gets back from the tools when the customer gets something wrong."""

    def setUp(self):
        """
        Patches out close_old_connections (see the module docstring), and
        puts mail on the console backend the same way watches/tests.py does,
        so nothing here can send a real email even if .env says brevo.
        """
        patcher = patch.object(mcp_server, "close_old_connections")
        patcher.start()
        self.addCleanup(patcher.stop)

        email_factory._backend_instance = None
        email_factory.get_active_backend()

    def make_watch(self, **overrides) -> Watch:
        """An active laptop watch for ada@example.com."""
        fields = {
            "email": "ada@example.com",
            "category": Category.LAPTOP,
            "max_price": Decimal("650000"),
        }
        fields.update(overrides)
        return Watch.objects.create(**fields)

    def test_check_and_cancel_give_the_same_not_found_for_every_bad_lookup(self):
        """
        A blank code, a blank email, the right code with someone else's
        email, and a code that doesn't exist all get the exact same reply
        from both tools. If any of them differed, the reply itself would
        tell someone guessing which half they had right.
        """
        watch = self.make_watch()
        bad_lookups = [
            ("", watch.email),
            (watch.code, ""),
            (watch.code, "someone-else@example.com"),
            ("NOPE1234", watch.email),
        ]

        for code, email in bad_lookups:
            with self.subTest(code=code, email=email):
                self.assertEqual(mcp_server.check_watch(code, email), {"error": mcp_server.NOT_FOUND})
                self.assertEqual(mcp_server.cancel_watch(code, email), {"error": mcp_server.NOT_FOUND})

        watch.refresh_from_db()
        self.assertEqual(watch.status, Watch.Status.ACTIVE)

    def test_cancel_watch_tool_says_when_a_watch_was_already_cancelled(self):
        """The second cancel reports the watch as already cancelled instead of claiming it just cancelled it."""
        watch = self.make_watch()

        first = mcp_server.cancel_watch(watch.code, watch.email)
        second = mcp_server.cancel_watch(watch.code, watch.email)

        self.assertTrue(first["cancelled"])
        self.assertFalse(second["cancelled"])
        self.assertEqual(second["message"], "This watch was already cancelled.")

    def test_watch_error_comes_back_as_an_error_dict(self):
        """
        A WatchError is a problem the customer can fix, so the tool returns
        its message as {"error": ...} for the agent to pass on, instead of
        letting it surface as a failed tool call.
        """
        search = mcp_server.search_stock(category="tablet")
        create = mcp_server.create_watch(email="not-an-email", max_price_naira=500000)

        self.assertEqual(search, {"error": "We only stock phones and laptops. Please choose one of those, or any device."})
        self.assertEqual(create, {"error": "That email address doesn't look right. Please check it and try again."})
        self.assertEqual(Watch.objects.count(), 0)


class BearerTokenMiddlewareTests(SimpleTestCase):
    """The token check in front of /mcp, driven with hand-built ASGI scopes."""

    TOKEN = "test-token"

    def setUp(self):
        """
        A stand-in for the real app that records which requests got through
        and answers 200, so a test can tell "passed through" from "stopped
        at the middleware".
        """
        self.reached = []

        async def inner_app(scope, receive, send):
            self.reached.append(scope["type"])
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"ok"})

        self.middleware = BearerTokenMiddleware(inner_app, self.TOKEN)

    def call(self, path: str, authorization: str | None = None) -> int:
        """Sends one HTTP request through the middleware and returns the response status."""
        headers = [(b"authorization", authorization.encode())] if authorization is not None else []
        scope = {"type": "http", "method": "POST", "path": path, "headers": headers}
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(self.middleware(scope, receive, send))
        return next(m["status"] for m in sent if m["type"] == "http.response.start")

    def test_mcp_without_the_right_token_gets_401(self):
        """No header, a wrong token, and the token without "Bearer " are all turned away before the app."""
        self.assertEqual(self.call("/mcp"), 401)
        self.assertEqual(self.call("/mcp", "Bearer wrong-token"), 401)
        self.assertEqual(self.call("/mcp", self.TOKEN), 401)
        self.assertEqual(self.reached, [])

    def test_mcp_with_the_token_passes_through(self):
        """The exact "Bearer <token>" header reaches the app."""
        self.assertEqual(self.call("/mcp", f"Bearer {self.TOKEN}"), 200)
        self.assertEqual(self.reached, ["http"])

    def test_other_paths_and_lifespan_pass_without_a_token(self):
        """
        Admin and the cancel links have their own protection, so they pass
        without the token. Lifespan events must pass too, or the MCP session
        manager never starts.
        """
        self.assertEqual(self.call("/admin/login/"), 200)

        async def receive():
            return {"type": "lifespan.startup"}

        async def send(message):
            pass

        asyncio.run(self.middleware({"type": "lifespan"}, receive, send))
        self.assertEqual(self.reached, ["http", "lifespan"])
