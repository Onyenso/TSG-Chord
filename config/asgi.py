"""
ASGI config for tsg_chord project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/asgi/
"""

import os

from decouple import config
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', config('DJANGO_SETTINGS_MODULE'))

# Django must load first, since the MCP module imports chord.models
django_asgi_app = get_asgi_application()

from starlette.applications import Starlette
from starlette.routing import Mount
from mcp.server.transport_security import TransportSecuritySettings

from chord.mcp_server import mcp

# Probe only: allow any Host so a tunnel URL works. Lock this down for the real server.
mcp_app = mcp.streamable_http_app(
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

application = Starlette(
    routes=[*mcp_app.routes, Mount("/", app=django_asgi_app)],
    lifespan=lambda app: mcp.session_manager.run(),
)
