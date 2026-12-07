import os
from contextlib import asynccontextmanager

import jwt
from fastapi import FastAPI
from redis import Redis

from .api import feed, games, users
from .core.auth_config import AuthSettings
from .core.db_config import get_db_engine
from .core.game_heat import get_heat_weights
from .repositories.database_init import initialize_database
from .services.google_login import JWKS_URL, GoogleLogin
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
    app.state.redis = Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True, socket_connect_timeout=5, socket_timeout=5,
    )
    try:
        app.state.redis.ping()
        initialize_database()
        yield
    finally:
        app.state.redis.close()
        get_db_engine().dispose()


app = FastAPI(lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
register_exception_handlers(app)
app.include_router(users.router)
app.include_router(games.router)
app.include_router(feed.router)
