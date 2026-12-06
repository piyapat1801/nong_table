#!/usr/bin/env python3
"""
TableDeck — Local FastAPI Control Room Server (127.0.0.1:8787)
Thin entrypoint over the modular `app/` package.
"""
import os

import uvicorn

from app.main import app  # noqa: F401

if __name__ == "__main__":
    port = int(os.environ.get("TABLEDECK_PORT", "8787"))
    print(f"TableDeck Server running at http://127.0.0.1:{port}", flush=True)
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=5,
    )
