"""Start the web server."""

import os
from pathlib import Path

import uvicorn

from .database import Database
from .discovery import PORT
from .web import create_app


def main() -> None:
    version = os.environ.get("KITCHEN_VERSION", "dev")
    data_dir = Path(os.environ.get("KITCHEN_DATA_DIR", "/data"))

    database = Database(data_dir / "kitchen.db")
    database.migrate()
    database.record_version(version)

    print(f"Kitchen {version} started, database at {database.path}", flush=True)
    uvicorn.run(
        create_app(database, version),
        host="0.0.0.0",
        port=PORT,
        # The client address must stay the real peer, because access depends on it.
        proxy_headers=False,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
