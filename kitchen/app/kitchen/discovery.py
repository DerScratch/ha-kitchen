"""Tell Home Assistant about the MCP server, so that it offers to add the AI tools."""

import json
import os
import socket
import urllib.request

from .access import MCP_PATH

PORT = 8099


def announce(access_key: str) -> None:
    """Send the address and key to Home Assistant. Repeating this changes nothing."""
    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if not supervisor_token:
        return  # Not running as an app, for example in development.
    config = {"url": f"http://{socket.gethostname()}:{PORT}{MCP_PATH}", "token": access_key}
    request = urllib.request.Request(
        os.environ.get("SUPERVISOR_URL", "http://supervisor") + "/discovery",
        json.dumps({"service": "mcp", "config": config}).encode(),
        {"Authorization": f"Bearer {supervisor_token}", "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except OSError as error:
        # The rest of the app works without this.
        print(f"Home Assistant could not be told about the AI tools: {error}", flush=True)
