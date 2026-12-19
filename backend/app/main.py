from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from . import (
    accounts,
    conversations,
    game_metadata_routes,
    library,
    library_analysis_routes,
    personal_info,
    privacy,
    steam_routes,
)
from .core import AppError, Database, Settings, now, uid
from .game_metadata import GameMetadataService
from .integrations.recommendation_clients import ChatCompletionModel
from .integrations.unimplemented import Providers
from .library_analysis import LibraryAnalysisService
from .models import (
    Base,
    GameFact,
    ImportJob,
    LibraryEntry,
    PlatformSnapshot,
    QueueItem,
    RuntimeMetadata,
    SteamLink,
    SuggestedQueue,
    TaskRequest,
    User,
)
from .observability import event_logger
from .personal_records import StoredPersonalInfo
from .schemas import ErrorResponse
from .security import RateLimiter, password_hasher, validate_csrf
from .steam import (
    DEMO_GAMES,
    DEMO_REFERENCE_GAMES,
    DemoSteam,
    RealSteam,
    SteamGame,
    game_reference,
    merge_import,
)
from .tasks import Runtime


def create_app(settings: Settings | None = None, providers: Providers | None = None, steam=None) -> FastAPI:
    settings = settings or Settings()
    settings.check()
    db = Database(settings)

    @asynccontextmanager
    async def lifespan(app):
        import asyncio

        app.state.runtime.loop = asyncio.get_running_loop()
        app.state.event_logger = event_logger(settings)
        if settings.auto_create_schema:
            Base.metadata.create_all(db.engine)
        with db.session() as session:
            mode = session.get(RuntimeMetadata, "app_mode")
            if mode and mode.value != settings.app_mode:
                if settings.app_mode == "unified" and mode.value in {"real", "demo"}:
                    mode.value = "unified"
                else:
                    raise RuntimeError("Database mode cannot be changed without migrating to unified mode")
            if mode is None:
                session.add(RuntimeMetadata(key="app_mode", value=settings.app_mode))
            session.execute(
                update(TaskRequest)
                .where(TaskRequest.status.in_(["queued", "running"]))
                .values(status="interrupted", finished_at=now(), error_code="SERVER_RESTARTED")
            )
            session.execute(
                update(ImportJob)
                .where(ImportJob.status.in_(["queued", "running"]))
                .values(status="interrupted", finished_at=now(), error_code="SERVER_RESTARTED")
            )
            session.commit()
        await privacy.maintenance(app)
        if settings.app_mode in {"unified", "demo"}:
            seed_demo(app)
        app.state.library_analysis.recover()
        app.state.game_metadata.recover()
        app.state.runtime.spawn(app.state.library_analysis.maintain())
        app.state.runtime.spawn(app.state.game_metadata.maintain())
        app.state.runtime.spawn(privacy.maintenance_loop(app))
        yield
        await app.state.runtime.stop()
        for handler in app.state.event_logger.handlers:
            handler.close()
        db.engine.dispose()

    app = FastAPI(
        title="ELYSIUM API",
        version="0.1.0",
        lifespan=lifespan,
        description="个人游戏库、Steam 接入和个人记录；推荐和攻略通过接口扩展。",
        docs_url="/api/v1/docs",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,
        responses={
            code: {"model": ErrorResponse, "description": description}
            for code, description in {
                400: "请求状态无效", 401: "未登录或凭证无效", 403: "权限、CSRF 或授权校验失败",
                404: "资源不存在或不属于当前用户", 409: "版本、状态或幂等冲突",
                410: "上下文或结果过期", 422: "参数校验失败", 429: "频率或工具预算超限",
                501: "预留模块尚未实现", 503: "配置缺失或依赖暂不可用", 504: "上游或任务超时",
            }.items()
        },
    )
    # Preserve the former direct-backend documentation addresses.
    @app.get("/docs", include_in_schema=False)
    def legacy_docs():
        from fastapi.responses import RedirectResponse

        return RedirectResponse("/api/v1/docs")

    @app.get("/openapi.json", include_in_schema=False)
    def legacy_openapi():
        return app.openapi()
    app.state.settings, app.state.db, app.state.runtime = settings, db, Runtime()
    app.state.library_analysis = LibraryAnalysisService(db, app.state.runtime, settings)
    app.state.game_metadata = GameMetadataService(db, settings)
    app.state.providers = providers or Providers()
    app.state.profile_model = ChatCompletionModel(settings, timeout_seconds=5)
    if providers is None:
        from .integrations.tool_agent import ToolAgent

        if settings.agent_engine == "langchain":
            app.state.providers.recommendation = ToolAgent(settings, "recommendation")
            app.state.providers.guide = ToolAgent(settings, "guide")
        else:
            from .integrations.guide import GuideAgent
            from .integrations.recommendation import RecommendationAgent

            app.state.providers.recommendation = RecommendationAgent(settings)
            app.state.providers.guide = GuideAgent(settings)
            app.state.providers.outside_recommendation = ToolAgent(settings, "recommendation")
    if app.state.providers.personal_info is None:
        app.state.providers.personal_info = StoredPersonalInfo(db)
    app.state.steam = steam or RealSteam(settings)
    app.state.demo_steam = DemoSteam()
    app.state.limiter = RateLimiter()
    app.state.dummy_password_hash = password_hasher.hash("dummy-account-not-a-credential")

    def error_response(error, request):
        return JSONResponse(
            {
                "error": {
                    "code": error.code,
                    "message": error.message,
                    "retryable": error.retryable,
                    "details": error.details,
                },
                "trace_id": getattr(request.state, "trace_id", uid()),
            },
            status_code=error.status,
        )

    @app.exception_handler(AppError)
    async def application_error(request, error):
        return error_response(error, request)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Pydantic's raw error input could include a password; only expose locations and messages.
        fields = [
            {"field": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
            for item in error.errors()
        ]
        return error_response(AppError(422, "VALIDATION_ERROR", "输入不符合要求", fields=fields), request)

    @app.exception_handler(IntegrityError)
    async def integrity_error(request, error):
        return error_response(AppError(409, "DATA_CONFLICT", "数据已变化，请刷新后重试"), request)

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        import time

        started = time.monotonic()
        request.state.trace_id = uid()
        try:
            if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path.startswith("/api/"):
                validate_csrf(request)
            response = await call_next(request)
        except AppError as error:
            response = error_response(error, request)
        response.headers["X-Request-ID"] = request.state.trace_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        logger = getattr(app.state, "event_logger", None)
        if logger:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            logger.info(
                "http_request",
                extra={
                    "trace_id": request.state.trace_id,
                    "route": route,
                    "method": request.method,
                    "status": response.status_code,
                    "duration_ms": round((time.monotonic() - started) * 1000, 2),
                },
            )
        return response

    for router in (
        accounts.router,
        library.router,
        library_analysis_routes.router,
        game_metadata_routes.router,
        steam_routes.router,
        conversations.router,
        personal_info.router,
        privacy.router,
    ):
        app.include_router(router, prefix="/api/v1")

    @app.get("/api/v1/capabilities", tags=["系统"])
    def capabilities():
        return {
            "mode": settings.app_mode,
            "steam_configured": bool(settings.steam_web_api_key),
            "demo_available": settings.app_mode in {"unified", "demo"},
            "library_analysis": True,
            "game_metadata": True,
            "modules": {
                key: {"available": bool(getattr(app.state.providers, key).available)}
                for key in ("recommendation", "guide", "personal_info")
            },
        }

    @app.get("/health/live", tags=["系统"])
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["系统"])
    def ready():
        with db.session() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ready"}

    if settings.serve_frontend:
        frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        if not frontend.is_dir():
            raise RuntimeError("Build frontend first: cd frontend && npm run build")
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")

    original_openapi = app.openapi

    def documented_openapi():
        if app.openapi_schema is not None:
            return app.openapi_schema
        document = original_openapi()
        document.setdefault("components", {}).setdefault("securitySchemes", {}).update({
            "SessionCookie": {"type": "apiKey", "in": "cookie", "name": "elysium_session",
                              "description": "通过本地账户登录获得的 HttpOnly Cookie；浏览器自动携带。"},
            "CSRFToken": {"type": "apiKey", "in": "header", "name": "X-CSRF-Token",
                          "description": "先调用 /auth/csrf；使用同一 Cookie 会话，并在登录后重新取得。"},
            "DeletionStatusToken": {"type": "http", "scheme": "bearer",
                                    "description": "仅用于账户删除状态，值来自删除响应的 status_token。"},
        })
        public = {"/api/v1/auth/csrf", "/api/v1/auth/register", "/api/v1/auth/login",
                  "/api/v1/auth/demo", "/api/v1/capabilities", "/health/live", "/health/ready"}
        for path, operations in document["paths"].items():
            for method, operation in operations.items():
                if method not in {"get", "post", "patch", "delete", "put", "head", "options"}:
                    continue
                security = {}
                if path == "/api/v1/me/deletion-status":
                    security["DeletionStatusToken"] = []
                elif path not in public:
                    security["SessionCookie"] = []
                if method not in {"get", "head", "options"}:
                    security["CSRFToken"] = []
                operation["security"] = [security] if security else []
        app.openapi_schema = document
        return document

    app.openapi = documented_openapi
    return app


def seed_demo(app):
    """Install the supplied reference fixtures once, without deleting user data."""
    with app.state.db.session() as db:
        user = db.scalar(select(User).where(User.is_demo.is_(True)))
        fresh = user is None
        if fresh:
            user = User(
                username="demo" if not db.scalar(select(User.id).where(User.username == "demo")) else "demo_" + uid()[:8],
                password_hash=password_hasher.hash("ElysiumDemo2026"),
                ai_context_consent=False,
                is_demo=True,
            )
            db.add(user)
            db.flush()
            db.add(SuggestedQueue(user_id=user.id))
            db.add(SteamLink(user_id=user.id, steam_id=f"demo-{user.id[:12]}"))
            db.flush()
        if db.get(RuntimeMetadata, "demo_reference_ui_v2"):
            return
        previous = db.scalar(
            select(ImportJob).where(
                ImportJob.user_id == user.id, ImportJob.idempotency_key == "reference-ui-v2"
            )
        )
        link = db.get(SteamLink, user.id)
        if not link:  # Respect an existing account's explicit unlink action.
            return
        active = db.scalar(
            select(ImportJob).where(ImportJob.user_id == user.id, ImportJob.status.in_(["queued", "running"]))
        )
        if active:
            return
        job = previous or ImportJob(
            user_id=user.id,
            link_revision=link.revision,
            steam_id=link.steam_id,
            idempotency_key="reference-ui-v2",
        )
        if previous is None:
            db.add(job)
        else:
            job.status, job.link_revision = "queued", link.revision
        db.commit()
        merge_import(
            db,
            job.id,
            [
                SteamGame(appid=appid, name=name, playtime_forever=minutes)
                for appid, name, minutes in DEMO_GAMES
            ],
        )
        for value in DEMO_REFERENCE_GAMES:
            reference = game_reference(db, value["app_id"])
            entry = db.scalar(
                select(LibraryEntry).where(
                    LibraryEntry.user_id == user.id, LibraryEntry.game_ref == reference.id
                )
            )
            if entry is None:
                entry = LibraryEntry(
                    user_id=user.id,
                    game_ref=reference.id,
                    display_name=value["name"],
                    ownership="owned" if value["owned"] else "not_owned",
                )
                db.add(entry)
                db.flush()
                db.add(
                    PlatformSnapshot(
                        entry_id=entry.id,
                        source_steam_id=link.steam_id,
                        app_id=value["app_id"],
                        name=value["name"],
                        playtime_minutes=round((value["hours"] or 0) * 60),
                        import_job_id=job.id,
                    )
                )
            tags = db.scalar(
                select(GameFact).where(GameFact.entry_id == entry.id, GameFact.fact_type == "tags")
            )
            if tags is None:
                db.add(GameFact(entry_id=entry.id, fact_type="tags", value=value["tags"], source_kind="demo"))
        if not db.scalar(select(QueueItem).where(QueueItem.user_id == user.id)):
            for position, app_id in enumerate([105600, 413150, 367520]):
                reference = game_reference(db, app_id)
                db.add(QueueItem(user_id=user.id, game_ref=reference.id, position=position))
            db.get(SuggestedQueue, user.id).revision += 1
        # Old, untouched auto-seeded examples remain recoverable in the archive.
        # Edited records and manually created games are never changed here.
        legacy = db.scalars(
            select(LibraryEntry)
            .join(PlatformSnapshot, PlatformSnapshot.entry_id == LibraryEntry.id)
            .join(ImportJob, ImportJob.id == PlatformSnapshot.import_job_id)
            .where(
                LibraryEntry.user_id == user.id,
                LibraryEntry.name_overridden.is_(False),
                PlatformSnapshot.app_id.in_([1174180, 588650]),
                ImportJob.idempotency_key == "initial-demo-library",
            )
        )
        for entry in legacy:
            if not entry.archived and not db.scalar(
                select(GameFact).where(GameFact.entry_id == entry.id, GameFact.source_kind == "user")
            ):
                entry.archived = True
                entry.revision += 1
        db.add(RuntimeMetadata(key="demo_reference_ui_v2", value="installed"))
        db.commit()
