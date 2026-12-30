"""Tell Home Assistant about the MCP server, so that it offers to add the AI tools."""

import socket

from . import supervisor
from .access import MCP_PATH

PORT = 8099


def announce(access_key: str) -> None:
    """Send the address and key to Home Assistant. Repeating this changes nothing."""
    if not supervisor.available():
        return
    config = {"url": f"http://{socket.gethostname()}:{PORT}{MCP_PATH}", "token": access_key}
    try:
        supervisor.post("/discovery", {"service": "mcp", "config": config})
    except OSError as error:
        # The rest of the app works without this.
        print(f"Home Assistant could not be told about the AI tools: {error}", flush=True)
