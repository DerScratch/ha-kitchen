"""Who may use the app: people through ingress, and Home Assistant itself with a key."""

import hmac

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .database import Database

MCP_PATH = "/mcp"

# Home Assistant signs the user in and then forwards requests from this address.
INGRESS_PROXY = "172.30.32.2"

# Localhost is the container itself (its health check), or a developer's computer.
ALLOWED_CLIENTS = {INGRESS_PROXY, "127.0.0.1"}


class RestrictAccess:
    """Require the access key for the MCP server, and an allowed client for all the rest."""

    def __init__(self, app: ASGIApp, database: Database) -> None:
        self.app = app
        self.database = database

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (response := self._refusal(scope)):
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _refusal(self, scope: Scope) -> PlainTextResponse | None:
        if scope["path"] == MCP_PATH:
            expected = f"Bearer {self.database.access_key()}"
            given = Headers(scope=scope).get("authorization", "")
            if hmac.compare_digest(given.encode(), expected.encode()):
                return None
            return PlainTextResponse(
                "The access key is missing or wrong.", 401, {"WWW-Authenticate": "Bearer"}
            )
        client = scope.get("client")
        if client is None or client[0] not in ALLOWED_CLIENTS:
            return PlainTextResponse("Open Kitchen from Home Assistant.", 403)
        return None
