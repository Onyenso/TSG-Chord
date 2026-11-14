"""
WSGI entry point, kept from the Django project template.

The project is meant to run under ASGI (config/asgi.py), because the MCP
endpoint Chord calls only exists in the ASGI app. Served through this
file, Django's pages (admin, cancel links) would work but /mcp would not.
"""

import os

from decouple import config
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', config('DJANGO_SETTINGS_MODULE'))

application = get_wsgi_application()
