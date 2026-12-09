from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..core.auth_config import AUTH_PATH
from ..core.security import TOKEN_PART, hash_session_secret, encode_access_token
from ..schemas.users import UserAuthResponse
from ..services.exceptions import AuthenticationRequired
from ..services.users import SessionTokens, get_user_id_by_access_token


COOKIE = "refresh_token"
bearer = HTTPBearer(auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def require_same_origin(request: Request) -> None:
    """拒绝浏览器发起的跨源写操作。"""
    origin = request.headers.get("origin")
    if (origin is not None and origin not in request.app.state.auth.origins) or (
        request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "请求来源无效。")


def parse_refresh_cookie(request: Request) -> tuple[str, str] | None:
    """解析合法的刷新 Cookie，传递会话 ID 和凭据摘要。"""
    sid, _, secret = request.cookies.get(COOKIE, "").partition(".")
    if TOKEN_PART.fullmatch(sid) and TOKEN_PART.fullmatch(secret):
        return sid, hash_session_secret(secret)
    return None


def get_refresh_cookie_options(request: Request) -> dict:
    """返回写入与删除刷新 Cookie 共用的作用域和安全属性。"""
    return {"path": AUTH_PATH, "httponly": True,
            "secure": request.app.state.auth.secure_cookie, "samesite": "strict"}


def set_refresh_cookie(request: Request, response: Response, tokens: SessionTokens) -> None:
    """写入刷新 Cookie，并禁止缓存会话响应。"""
    response.set_cookie(COOKIE, f"{tokens.sid}.{tokens.secret}", max_age=tokens.max_age, **get_refresh_cookie_options(request))
    response.headers["Cache-Control"] = "no-store"


def create_auth_response(request: Request, response: Response, tokens: SessionTokens) -> UserAuthResponse:
    """将服务层会话转换成原有的 Cookie 和访问令牌响应。"""
    set_refresh_cookie(request, response, tokens)
    return UserAuthResponse(access_token=encode_access_token(
        tokens.user_id, tokens.sid, request.app.state.auth.jwt_secret,
    ))


def get_current_user_id(request: Request, credentials: BearerCredentials) -> str:
    """要求有效的 Bearer JWT，并解析当前账号。"""
    if not credentials:
        raise AuthenticationRequired()
    return get_user_id_by_access_token(request.app.state.redis, credentials.credentials, request.app.state.auth.jwt_secret)


def get_optional_user_id(request: Request, credentials: BearerCredentials) -> str | None:
    """允许游客访问，已提供的凭据仍须有效。"""
    return get_current_user_id(request, credentials) if credentials else None
