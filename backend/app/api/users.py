from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from ..core.auth_config import AUTH_PATH, CALLBACK_PATH
from ..schemas.users import UserAuthResponse, UserInfoResponse, UserLoginRequest, UserRegisterRequest
from ..services import google_login, users
from ..services.exceptions import AuthenticationRequired
from ..utils.auth import (
    COOKIE, BearerCredentials, get_current_user_id, get_refresh_cookie_options, create_auth_response,
    parse_refresh_cookie, require_same_origin, set_refresh_cookie,
)


router = APIRouter()
SessionUser = Annotated[str, Depends(get_current_user_id)]


@router.post(f"{AUTH_PATH}/register", status_code=201, dependencies=[Depends(require_same_origin)], name="register")
def user_register(body: UserRegisterRequest) -> UserInfoResponse:
    """创建邮箱账号。"""
    return users.register_user(body.email, body.password)


@router.post(f"{AUTH_PATH}/login", dependencies=[Depends(require_same_origin)], name="login")
def user_login(body: UserLoginRequest, request: Request, response: Response) -> UserAuthResponse:
    """验证邮箱密码并签发本站会话。"""
    user_id = users.authenticate_user(body.email, body.password)
    return create_auth_response(request, response, users.create_user_session(request.app.state.redis, user_id))


def redirect_google_login(request: Request, path: str) -> RedirectResponse:
    """跳转到站内页面并清除本次 OAuth 流程 Cookie。"""
    response = RedirectResponse(path, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })
    response.delete_cookie(google_login.FLOW_COOKIE, path=CALLBACK_PATH, httponly=True, samesite="lax",
                           secure=request.app.state.auth.secure_cookie)
    return response


@router.get(f"{AUTH_PATH}/providers", name="providers")
def get_auth_providers(request: Request):
    """告知前端是否配置了 Google 登录。"""
    return {"google": request.app.state.google is not None}


@router.get(f"{AUTH_PATH}/google/start", name="google_start")
def start_google_login(request: Request):
    """启动 Google 授权并把 state 绑定到当前浏览器。"""
    google = request.app.state.google
    if google is None:
        return redirect_google_login(request, "/login?oauth=unavailable")
    url, state = google_login.start_google_login(request.app.state.redis, google)
    response = RedirectResponse(url, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })
    response.set_cookie(google_login.FLOW_COOKIE, state, max_age=google_login.FLOW_SECONDS,
                        path=CALLBACK_PATH, httponly=True, samesite="lax",
                        secure=request.app.state.auth.secure_cookie)
    return response


@router.get(CALLBACK_PATH, name="google_callback")
def complete_google_login(request: Request, state: str = "", code: str = "", error: str = ""):
    """完成 Google 登录并设置本站刷新 Cookie。"""
    app_state = request.app.state
    try:
        user_id = google_login.complete_google_login(
            app_state.redis, app_state.google, app_state.google_jwks,
            state, request.cookies.get(google_login.FLOW_COOKIE, ""), code, error,
        )
    except google_login.OAuthFlowError as failure:
        return redirect_google_login(request, f"/login?oauth={failure}")
    response = redirect_google_login(request, "/create")
    set_refresh_cookie(request, response, users.create_user_session(app_state.redis, user_id))
    return response


@router.get(f"{AUTH_PATH}/me", name="me")
def get_user_info(response: Response, user_id: SessionUser) -> UserInfoResponse:
    """返回当前账号资料并禁止缓存。"""
    response.headers["Cache-Control"] = "no-store"
    return users.get_user_info(user_id)


@router.post(f"{AUTH_PATH}/refresh", dependencies=[Depends(require_same_origin)], name="refresh")
def refresh_user_session(request: Request, response: Response) -> UserAuthResponse:
    """轮换刷新 Cookie 并签发新的访问令牌。"""
    cookie = parse_refresh_cookie(request)
    if not cookie:
        raise AuthenticationRequired()
    tokens = users.rotate_user_session(request.app.state.redis, *cookie)
    return create_auth_response(request, response, tokens)


@router.post(f"{AUTH_PATH}/logout", status_code=204, dependencies=[Depends(require_same_origin)], name="logout")
def user_logout(request: Request, response: Response, credentials: BearerCredentials):
    """撤销当前会话，并清除浏览器的刷新 Cookie。"""
    token = credentials.credentials if credentials else None
    users.revoke_user_session(
        request.app.state.redis, token, parse_refresh_cookie(request), request.app.state.auth.jwt_secret,
    )
    response.delete_cookie(COOKIE, **get_refresh_cookie_options(request))
    response.headers["Cache-Control"] = "no-store"
