"""
Django URL routes.

/mcp is not listed here. It is not a Django view: config/asgi.py routes it
to the MCP server before a request ever reaches Django. Django only sees
the paths below.

  admin/    Django admin, where demo stock is added and repriced.
  watches/  the cancel link that is included in every watch email.
"""
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path("watches/", include("watches.urls"))
]
