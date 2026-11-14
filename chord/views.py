from django.shortcuts import render

# The chord app has no Django views. Its HTTP surface is the MCP server in
# chord/mcp_server.py, which config/asgi.py mounts at /mcp.
