"""Requests to the Supervisor, which also passes them on to Home Assistant."""

import json
import os
import urllib.request

from .errors import KitchenError


def available() -> bool:
    """Return False when not running as an app, for example in development."""
    return "SUPERVISOR_TOKEN" in os.environ


def post(path: str, data: dict) -> bytes:
    """Send data and return the answer. Raises an OSError if that fails."""
    request = urllib.request.Request(
        os.environ.get("SUPERVISOR_URL", "http://supervisor") + path,
        json.dumps(data).encode(),
        {
            "Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read()


def home_assistant(path: str, data: dict, purpose: str) -> str:
    """Send data to the API of Home Assistant. The purpose completes the error message."""
    try:
        return post(f"/core/api/{path}", data).decode()
    except OSError as error:
        raise KitchenError(f"Home Assistant can't be reached for {purpose}: {error}") from error
