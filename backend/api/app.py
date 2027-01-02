"""FastAPI application for My Anime Manager.

App assembly — middleware, routers, static files, lifecycle — lives here.
``backend.api`` re-exports ``app`` so
``uvicorn backend.api:app`` keeps working.
"""

import asyncio
import logging
import os
from time import perf_counter
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import config, data
from ..version import current_version
from ..clients.errors import MissingAPIKeyError
from ..utils.http_client import http_client_manager
from ..logging.logging_config import configure_logging, new_operation_id, operation_context
from ..services.subscriptions import initial_poll as initial_rss_poll
from ..services.mappings import sync as mapping_sync
from ..services.mappings import changes as mapping_changes
from ..db import mapping_changes as mapping_change_store
from ..services.metadata import refresh as nfo_refresh
from ..services.media import versions
from ..services.subscriptions import worker as rss_worker
from ..services.subscriptions import episode_download
from ..services.resources import worker as resource_worker
from ..services.torrent import recovery as torrent_recovery
from ..services.system import directory_tasks
from .routes_auth import admin, business_access, prepare_setup, router as auth_router
from .routes_watch import router as watch_router, webhook_router
from ..services.watch_sync.worker import worker as watch_worker
from .routes_downloader import router as downloader_router
from .routes_discovery import router as discovery_router
from .routes_explore import router as explore_router
from .routes_history import router as history_router
from .routes_rss import router as rss_router, poster_router
from .routes_resources import router as resources_router
from .routes_settings import router as settings_router
from .routes_system import router as system_router, frontend_router
from .routes_torrent import router as torrent_router

configure_logging()
logger = logging.getLogger(__name__)

_frontend_dist = Path(__file__).parent.parent.parent / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Startup/shutdown handling (replaces the deprecated @app.on_event)."""
    # ── Startup ──
    # Initialize the database before workers start.
    await asyncio.to_thread(data.mapping_count)
    await asyncio.to_thread(mapping_change_store.initialize)
    await asyncio.to_thread(prepare_setup)
    try:
        await asyncio.to_thread(config.initialize_media_dirs)
    except (OSError, ValueError):
        logger.exception("启动时初始化媒体目录失败，请在设置中检查路径和权限")
    nfo_refresh.initialize()
    # Mount static assets after all routes are registered (production mode)
    if _frontend_dist.exists() and _frontend_dist.is_dir():
        assets_dir = _frontend_dist / "assets"
        if assets_dir.exists():
            _app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

    # Auto-start directory watcher if WATCH_DIR env var is set
    watch_dir = os.environ.get("WATCH_DIR", "")
    if watch_dir:
        directory_tasks.start_watch(watch_dir)

    mapping_task = asyncio.create_task(mapping_sync.run_scheduler())
    versions_task = asyncio.create_task(versions.run_scheduler())
    recovery_task = asyncio.create_task(torrent_recovery.run_scheduler())
    resource_worker.start()
    watch_task = asyncio.create_task(watch_worker())

    yield

    # ── Shutdown ──
    logger.info("Shutting down background workers...")
    watch_task.cancel()
    await asyncio.gather(watch_task, return_exceptions=True)
    mapping_task.cancel()
    await asyncio.gather(mapping_task, return_exceptions=True)
    versions_task.cancel()
    await asyncio.gather(versions_task, return_exceptions=True)
    recovery_task.cancel()
    await asyncio.gather(recovery_task, return_exceptions=True)
    await initial_rss_poll.stop()
    await resource_worker.stop()
    await nfo_refresh.stop()
    await mapping_changes.stop()

    await directory_tasks.stop()

    # Stop RSS downloader
    try:
        await asyncio.wait_for(rss_worker.stop(), timeout=10)
        logger.info("RSS downloader stopped.")
    except (asyncio.TimeoutError, asyncio.CancelledError, Exception) as e:
        logger.warning("RSS downloader stop: %s", e)

    await torrent_recovery.stop()

    await episode_download.stop_nfo_tasks()
    await http_client_manager.aclose()
    logger.info("All workers stopped — safe to restart.")


app = FastAPI(
    title="My Anime Manager",
    description="TMDB + Bangumi 联动工具，为 Jellyfin 生成 NFO 元数据，支持 qBittorrent",
    version=current_version(),
    lifespan=lifespan,
)


@app.exception_handler(MissingAPIKeyError)
async def missing_api_key_handler(_request: Request, exc: MissingAPIKeyError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(mapping_change_store.MappingConflict)
async def mapping_conflict_handler(_request: Request, exc: mapping_change_store.MappingConflict):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.middleware("http")
async def log_request_context(request, call_next):
    operation_id = new_operation_id("http")
    started = perf_counter()
    with operation_context(operation_id):
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("HTTP 请求失败: method=%s path=%s", request.method, request.url.path)
            raise
        response.headers["X-Request-ID"] = operation_id
        logger.info("HTTP 请求完成: method=%s path=%s status=%d duration_ms=%.1f",
                    request.method, request.url.path, response.status_code,
                    (perf_counter() - started) * 1000)
        return response

app.include_router(auth_router)
app.include_router(webhook_router)
for business in (
    poster_router, explore_router, watch_router, discovery_router,
    torrent_router, rss_router, history_router, resources_router,
):
    app.include_router(business, dependencies=[Depends(business_access)])
for protected in (settings_router, downloader_router, system_router):
    app.include_router(protected, dependencies=[Depends(admin)])


@app.middleware("http")
async def browser_origin(request: Request, call_next):
    # 前端与 API 同源，开发环境通过 Vite 代理转发。
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            return JSONResponse({"detail": "不允许跨来源写入"}, status_code=403)
    result = await call_next(request)
    if request.url.path.startswith("/api/"):
        result.headers["Cache-Control"] = "no-store"
    return result


@app.get("/")
async def root():
    """Health check + status overview, or serve the frontend."""
    # If frontend is built, serve index.html
    index_path = _frontend_dist / "index.html"
    if index_path.exists():
        from fastapi.responses import FileResponse
        return FileResponse(
            str(index_path),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    return {"service": "My Anime Manager", "version": current_version()}


app.include_router(frontend_router)
