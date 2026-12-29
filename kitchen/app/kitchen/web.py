"""Web UI, served inside Home Assistant through ingress."""

from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.templating import Jinja2Templates
from starlette.types import ASGIApp, Receive, Scope, Send

from .database import Database

# Home Assistant signs the user in and then forwards requests from this address.
INGRESS_PROXY = "172.30.32.2"

MAX_NOTE_LENGTH = 1000

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


class OnlyAllowClient:
    """Reject everyone except the ingress proxy: the app has no login of its own."""

    def __init__(self, app: ASGIApp, allowed_client: str) -> None:
        self.app = app
        self.allowed_client = allowed_client

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            client = scope.get("client")
            if client is None or client[0] != self.allowed_client:
                response = PlainTextResponse("Open Kitchen from Home Assistant.", 403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(database: Database, version: str, allowed_client: str = INGRESS_PROXY) -> Starlette:
    def index(request: Request) -> Response:
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "version": version,
                "history": database.version_history(),
                "note": database.note(),
                "max_note_length": MAX_NOTE_LENGTH,
            },
        )

    async def save_note(request: Request) -> Response:
        async with request.form() as form:
            text = str(form.get("note", "")).strip()
        if len(text) > MAX_NOTE_LENGTH:
            return PlainTextResponse("The note is too long.", 400)
        database.save_note(text)
        # Relative, because ingress serves the app below a path that changes.
        return RedirectResponse("./", 303)

    def health(request: Request) -> Response:
        database.version_history()
        return JSONResponse({"status": "ok", "version": version})

    return Starlette(
        routes=[
            Route("/", index),
            Route("/note", save_note, methods=["POST"]),
            Route("/health", health),
        ],
        middleware=[Middleware(OnlyAllowClient, allowed_client=allowed_client)],
    )
