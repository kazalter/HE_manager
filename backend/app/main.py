import logging
import os
import stat
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import (
    auth,
    database,
    models,
)
from .database import engine
from .assistant import models as assistant_models
from .routers import assistant as assistant_routes
from .routers import auth as auth_routes
from .routers import audio as audio_routes
from .routers import auto_sync as auto_sync_routes
from .routers import bd2 as bd2_routes
from .routers import creators as creators_routes
from .routers import dedup as dedup_routes
from .routers import dot_audit as dot_audit_routes
from .routers import external as external_routes
from .routers import discard as discard_routes
from .routers import l2d as l2d_routes
from .routers import viewer as viewer_routes
from .routers import viewer_assets
from .routers import crosscore as crosscore_routes
from .routers import manga_chapters
from .routers import media as media_routes
from .routers import opds as opds_routes
from .routers import pawchive as pawchive_routes
from .routers import recommend as recommend_routes
from .routers import root as root_routes
from .routers import stats as stats_routes
from .routers import system as system_routes
from .routers import webdav as webdav_routes
from .routers import x_import as x_import_routes
from .dedup import worker as dedup_worker
from .services import job_lifecycle, media_fts
from .services.external.pawchive import creator_images as pawchive_creator_images, downloader as pawchive_downloader
from .services.external.pawchive.media_cache import media_cache as pawchive_media_cache
from .services.thumbnails import (
    THUMBNAIL_DIR,
    accel_thumbnail_response,
    cleanup_orphaned_thumbnails,
    should_accel_thumbnail,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
from .services.assistant_runtime_logs import install_collector
install_collector()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Run DB schema migrations
    models.Base.metadata.create_all(bind=engine)
    from .migrations import run_schema_migrations
    run_schema_migrations()
    database.secure_data_permissions()
    db = database.SessionLocal()
    try:
        auth.cleanup_access_tokens(db)
        job_lifecycle.recover_folder_scans(db)
    finally:
        db.close()

    # Startup tasks
    from .assistant.operation_jobs import recover_operation_jobs
    recover_operation_jobs()
    from .assistant.file_actions import recover_file_operations
    recover_file_operations()
    assistant_routes.scan_jobs.recover_scan_jobs()
    job_lifecycle.recover_interrupted_jobs()
    pawchive_downloader.recover_interrupted_attachments()
    pawchive_media_cache.reset_for_startup()
    if os.getenv("HE_PAWCHIVE_ENABLED", "0").lower() in {"1", "true", "yes", "on"}:
        pawchive_creator_images.warm_persisted_favorites()
    job_lifecycle.cleanup_job_history()
    dedup_worker.recover_checking_jobs()
    from .services.media_discard import recover_pending_cleanup
    recover_pending_cleanup()
    auto_sync_routes.init_scheduler()
    media_fts.install_fts_session_hooks()
    threading.Thread(target=cleanup_orphaned_thumbnails, name="cleanup-thumbnails", daemon=True).start()
    threading.Thread(
        target=media_fts.rebuild_media_fts_background,
        args=(database.SessionLocal,),
        name="media-fts-sync",
        daemon=True,
    ).start()
    assistant_routes.sessions.start_background()
    try:
        yield
    finally:
        await assistant_routes.sessions.stop_background()
        auto_sync_routes.stop_scheduler()
        dedup_worker.stop(timeout=2.0)
        assistant_routes.scan_jobs.shutdown_pool(wait=False)
        from .assistant.operation_jobs import shutdown_pool as shutdown_operation_pool
        shutdown_operation_pool(wait=False)
        from .services import bd2_runtime
        bd2_runtime._bd2_terminate_active_process()
        from .services.assistant_runtime_logs import flush_events
        flush_events(timeout=2.0)

_docs_enabled = os.getenv("HE_ENABLE_DOCS", "").lower() in {"1", "true", "yes", "on"}
app = FastAPI(
    title="HE Manager API",
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
    lifespan=lifespan,
)


def _cors_origins() -> list[str]:
    raw = os.getenv("HE_ALLOWED_ORIGINS", "").strip()
    if raw:
        return [origin.strip() for origin in raw.split(",") if origin.strip()]
    # Keep development and Sakura-FRP ad-hoc access working by default. The app
    # does not use cookie auth, so credentials stay disabled below.
    return ["*"]

app.include_router(assistant_routes.router)
app.include_router(dot_audit_routes.router)
app.include_router(stats_routes.router)
app.include_router(creators_routes.router)
app.include_router(dedup_routes.router)
app.include_router(external_routes.router)
app.include_router(pawchive_routes.router)
app.include_router(auto_sync_routes.router)
app.include_router(bd2_routes.router)
app.include_router(auth_routes.router)
app.include_router(media_routes.router)
app.include_router(manga_chapters.router)
app.include_router(opds_routes.router)
app.include_router(webdav_routes.router)
app.include_router(crosscore_routes.router)
app.include_router(viewer_routes.router)
app.include_router(viewer_assets.router)
app.include_router(l2d_routes.router)
app.include_router(discard_routes.router)
app.include_router(audio_routes.router)
app.include_router(recommend_routes.router)
app.include_router(system_routes.router)
app.include_router(x_import_routes.router)
app.include_router(root_routes.router)

class CachedThumbnailStaticFiles(StaticFiles):
    """Serve thumbnail files with private browser caching and optional X-Accel-Redirect."""

    async def get_response(self, path: str, scope):
        if should_accel_thumbnail(scope.get("headers", ())):
            full_path, stat_result = self.lookup_path(path)
            if stat_result is not None and stat.S_ISREG(stat_result.st_mode):
                accel = accel_thumbnail_response(
                    full_path,
                    base_dir=self.directory,
                    cache_control="private, max-age=86400",
                )
                if accel is not None:
                    return accel
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "private, max-age=86400"
        return response


app.mount("/thumbnails", CachedThumbnailStaticFiles(directory=THUMBNAIL_DIR), name="thumbnails")


PUBLIC_PATHS = {
    "/healthz",
    "/auth/status",
    "/auth/login",
    "/auth/bootstrap",
}
ADMIN_PREFIXES = (
    "/users",
    "/folders",
    "/search-folder",
    "/system",
    "/external",
    "/x",
    "/dedup",
    "/auto-sync",
)
ADMIN_EXACT_PATHS = {
    "/ai/recommendations/config",
    "/recommend/manga-profiles/analyze",
    "/recommend/manga-metadata/analyze",
}


def _strip_api_prefix(path: str) -> str:
    return path[4:] if path.startswith("/api/") else path


def _public_path(path: str, method: str = "GET") -> bool:
    norm = _strip_api_prefix(path)
    if norm in PUBLIC_PATHS or norm.startswith("/bd2/characters"):
        return True
    # Assistant internal tool routes authenticate dedicated HE_TOOL_TOKEN via
    # assistant_tool_identities rather than user access_tokens.
    if norm.startswith("/assistant/internal/"):
        return True
    # Allow public GET access to static BD2 Spine assets, but never download management endpoints.
    if method.upper() == "GET" and norm.startswith("/bd2/spine") and not norm.startswith("/bd2/spine/download"):
        return True
    # Allow loading frontend SPA page and assets without auth (WebView access)
    if norm in {"/", "/index.html", "/favicon.ico"} or norm.startswith("/assets/"):
        return True
    return False


def _admin_path(method: str, path: str) -> bool:
    norm = _strip_api_prefix(path)
    # Personal Viewer reads and sync use the authenticated principal only.
    # Keep all user administration and resource writes under the admin gate.
    if (method, norm) in {
        ("POST", "/users/me/viewer/sync"),
        ("GET", "/users/me/viewer/catalog"),
        ("GET", "/users/me/viewer/cover"),
    }:
        return False
    if norm.startswith(ADMIN_PREFIXES):
        return True
    if norm in ADMIN_EXACT_PATHS or norm.startswith("/bd2/spine/download"):
        return True
    if method == "DELETE" and norm.startswith("/media/"):
        return True
    if method == "POST" and norm.startswith("/media/") and norm.endswith("/regenerate-thumbnail"):
        return True
    return False


def _with_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


def _json_error(status_code: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return _with_security_headers(
        JSONResponse(status_code=status_code, content={"detail": detail}, headers=headers)
    )


@app.middleware("http")
async def require_authenticated_request(request: Request, call_next):
    path = request.url.path
    norm_path = _strip_api_prefix(path)
    if request.method == "OPTIONS" or _public_path(path, request.method):
        response = await call_next(request)
    else:
        allow_basic = auth.basic_auth_allowed(path)
        basic_challenge = {"WWW-Authenticate": 'Basic realm="HE Manager"'} if allow_basic else None
        auth_header = request.headers.get("authorization")
        query_token = (
            request.query_params.get("token")
            if auth.query_token_allowed(request.method, path)
            else None
        )
        raw_token = auth.extract_token(
            authorization=auth_header,
            query_token=query_token,
        )
        if not raw_token and request.method == "GET" and norm_path.startswith("/l2d/models/"):
            raw_token = request.cookies.get("he_l2d_token")
        basic_creds = auth.parse_basic_authorization(auth_header) if (not raw_token and allow_basic) else None

        if not raw_token and not basic_creds:
            logger.warning("Auth intercepted: %s %s", request.method, path)
            return _json_error(401, "Missing access token", headers=basic_challenge)

        try:
            if raw_token:
                def authenticate():
                    db = database.SessionLocal()
                    try:
                        return auth.authenticate_request_token(db, raw_token)
                    finally:
                        db.close()

                user = auth.get_cached_request_user(raw_token)
                if user is None:
                    user = await run_in_threadpool(authenticate)
            else:
                username, password = basic_creds
                failure_key = auth.login_throttle._login_failure_key(request, username)

                def authenticate_basic():
                    db = database.SessionLocal()
                    try:
                        return auth.authenticate_basic_credentials(
                            db, username, password, failure_key=failure_key
                        )
                    finally:
                        db.close()

                user = auth.get_cached_basic_user(username, password)
                if user is None:
                    user = await run_in_threadpool(authenticate_basic)

            if _admin_path(request.method, path) and not user.is_admin:
                return _json_error(403, "Admin permission required")
            request.state.current_user = user
        except HTTPException as exc:
            headers = basic_challenge if exc.status_code == 401 else None
            return _json_error(exc.status_code, str(exc.detail), headers=headers)
        response = await call_next(request)

    return _with_security_headers(response)


# Registered after require_authenticated_request so CORSMiddleware is outermost
# and attaches CORS headers even on 401/403 auth responses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Mount frontend build directory (SPA) at the root
frontend_dist = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist"))
if os.path.isdir(frontend_dist):
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
