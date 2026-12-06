"""FastAPI application factory, lifespan wiring, routers, and SPA static serving."""
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import state
from app.routes import accounts, events, history, jobs, payments, presets, shops, telegram
from app.services.job_runner import restore_jobs_from_disk, session_watchdog
from app.services.login_manager import cleanup_login
from app.services.payment_manager import cleanup_payment_window


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    state.server_shutting_down = False
    restore_jobs_from_disk()
    state.sync_keep_awake()
    session_watchdog.start()
    try:
        yield
    finally:
        state.server_shutting_down = True
        state.close_all_sse()
        await session_watchdog.stop()

        pending = [t for t in state.job_tasks.values() if not t.done()]
        bg_pending = [t for t in list(state.background_tasks) if not t.done()]
        for t in pending + bg_pending:
            t.cancel()
        if pending or bg_pending:
            await asyncio.gather(*(pending + bg_pending), return_exceptions=True)

        for lkey in list(state.active_logins.keys()):
            await cleanup_login(lkey)
        for pkey in list(state.active_payments.keys()):
            await cleanup_payment_window(pkey)

        state.save_jobs_to_disk()
        state.keep_awake_mgr.reset()


def create_app() -> FastAPI:
    application = FastAPI(
        title="TableDeck Control Room",
        docs_url=None,
        redoc_url=None,
        lifespan=_lifespan,
    )

    port = os.environ.get("TABLEDECK_PORT", "8787").strip() or "8787"
    origins = list(dict.fromkeys([
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        "http://127.0.0.1:8787",
        "http://localhost:8787",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]))

    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(events.router)
    application.include_router(shops.router)
    application.include_router(accounts.router)
    application.include_router(jobs.router)
    application.include_router(presets.router)
    application.include_router(history.router)
    application.include_router(payments.router)
    application.include_router(telegram.router)

    if (state.WEB_DIST / "assets").exists():
        application.mount(
            "/assets",
            StaticFiles(directory=str(state.WEB_DIST / "assets")),
            name="assets",
        )

    @application.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        index_file = state.WEB_DIST / "index.html"
        if not index_file.exists():
            return JSONResponse(
                {"error": "UI ยังไม่ได้ build — รัน npm run build ในโฟลเดอร์ web/"},
                status_code=503,
            )
        if full_path:
            dist_root = state.WEB_DIST.resolve()
            candidate = (state.WEB_DIST / full_path).resolve()
            if dist_root in candidate.parents and candidate.exists() and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index_file)

    return application


app = create_app()
