"""
ASGI entry point for the project. Run it with uvicorn:

    uvicorn config.asgi:application --port 8000

The app has to run under ASGI, not `manage.py runserver`, because the MCP
server that Chord calls uses MCP's streamable HTTP transport, which is an
ASGI (Starlette) app. This file builds one ASGI app that serves both:

  - /mcp goes to the MCP server in chord/mcp_server.py (the four tools
    Chord calls: search_stock, create_watch, check_watch, cancel_watch).
  - Every other path (admin, the cancel links in emails) goes to Django.

Then it wraps that app in the bearer token check for /mcp and, in DEBUG,
in a static file handler.
"""

import os

from decouple import config
from django.core.asgi import get_asgi_application


os.environ.setdefault('DJANGO_SETTINGS_MODULE', config('DJANGO_SETTINGS_MODULE'))

# Django has to be set up before anything below is imported. The MCP server
# module imports watches.services, which imports the models, and importing
# models before get_asgi_application() has set Django up raises
# AppRegistryNotReady. That is why the imports below sit under this call
# instead of at the top of the file.
django_asgi_app = get_asgi_application()

from django.conf import settings
from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Mount

from django.core.exceptions import ImproperlyConfigured

from chord.auth import BearerTokenMiddleware
from chord.mcp_server import mcp


mcp_app = mcp.streamable_http_app(
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[*settings.ALLOWED_HOSTS, *(f"{host}:*" for host in settings.ALLOWED_HOSTS)],
    ),
)

application = Starlette(
    routes=[*mcp_app.routes, Mount("/", app=django_asgi_app)],
    lifespan=lambda app: mcp.session_manager.run(),
)


if settings.MCP_AUTH_TOKEN:
    application = BearerTokenMiddleware(application, settings.MCP_AUTH_TOKEN)
elif not settings.DEBUG:
    raise ImproperlyConfigured("MCP_AUTH_TOKEN must be set outside DEBUG.")


if settings.DEBUG:
    application = ASGIStaticFilesHandler(application)
