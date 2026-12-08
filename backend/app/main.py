import asyncio
from contextlib import asynccontextmanager

import jwt
from fastapi import FastAPI

from .api import create, feed, games, users
from .core.auth_config import AuthSettings
from .core.db_config import get_db_engine
from .core.game_heat import get_heat_weights
from .middleware.redis.client import create_session_redis
from .agent.workflow.graph import checkpoint_database
from .repositories.create import interrupted_tasks
from .repositories.database_init import initialize_database
from .services.google_login import JWKS_URL, GoogleLogin
from .services.create import recover_task
from .utils.exception_handlers import register_exception_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    """加载配置、初始化外部资源，并在关闭时释放连接。"""
    settings = app.state.auth = AuthSettings.from_env()
    get_heat_weights()
    app.state.google = (
        GoogleLogin(settings.google_client_id, settings.google_client_secret, settings.origin)
        if settings.google_client_id and settings.google_client_secret else None
    )
    app.state.google_jwks = jwt.PyJWKClient(JWKS_URL, timeout=8)
    app.state.redis = create_session_redis()
    try:
        app.state.redis.ping()
        initialize_database()
        checkpoint_database()
        recoveries = [asyncio.create_task(asyncio.to_thread(recover_task, task)) for task in interrupted_tasks()]
        try:
            yield
        finally:
            await asyncio.gather(*recoveries, return_exceptions=True)
    finally:
        app.state.redis.close()
        get_db_engine().dispose()


app = FastAPI(lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
register_exception_handlers(app)
app.include_router(users.router)
app.include_router(games.router)
app.include_router(feed.router)
app.include_router(create.router)
