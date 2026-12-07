import hashlib
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import jwt
import pymysql
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from redis import Redis
from redis.exceptions import RedisError


ACCESS_MINUTES = 15
SESSION_SECONDS = 7 * 24 * 60 * 60
AUTH_PATH = "/api/auth"
COOKIE = "refresh_token"
TOKEN_PART = re.compile(r"[A-Za-z0-9_-]{43}")
ROTATE = """
local ttl = redis.call('PTTL', KEYS[1])
if ttl <= 0 or redis.call('HGET', KEYS[1], 'refresh_token_hash') ~= ARGV[1] then
    return nil
end
local user = redis.call('HGET', KEYS[1], 'user_id')
if not user then return nil end
redis.call('HSET', KEYS[1], 'refresh_token_hash', ARGV[2])
return {user, ttl}
"""
REVOKE = """
if redis.call('HGET', KEYS[1], ARGV[1]) == ARGV[2] then
    redis.call('DEL', KEYS[1])
end
"""

passwords = PasswordHasher()
dummy_hash = passwords.hash(secrets.token_urlsafe(32))
bearer = HTTPBearer(auto_error=False)


def mysql():
    return pymysql.connect(
        host=os.getenv("MYSQL_HOST", "mysql"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
        connect_timeout=5,
        read_timeout=5,
        write_timeout=5,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    secret = os.environ["AUTH_JWT_SECRET"]
    if len(secret.encode()) < 32:
        raise ValueError("AUTH_JWT_SECRET must be at least 32 bytes")
    app.state.jwt_secret = secret
    app.state.origin = os.environ["AUTH_ORIGIN"].rstrip("/")
    app.state.secure_cookie = app.state.origin.startswith("https://")
    app.state.redis = Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True,
        socket_connect_timeout=5, socket_timeout=5,
    )
    try:
        app.state.redis.ping()
        with mysql() as connection, connection.cursor() as cursor:
            cursor.execute(Path(__file__).with_name("users.sql").read_text(encoding="utf-8"))
        yield
    finally:
        app.state.redis.close()


app = FastAPI(lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


class Credentials(BaseModel):
    email: Annotated[EmailStr, Field(max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class Registration(Credentials):
    password: Annotated[str, Field(min_length=8, max_length=128)]


class User(BaseModel):
    id: str
    email: str


class AccessToken(BaseModel):
    access_token: str
    token_type: str = "bearer"


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    return JSONResponse({"detail": "邮箱格式无效或密码长度不符合要求。"}, status_code=422)


@app.exception_handler(RedisError)
@app.exception_handler(pymysql.OperationalError)
async def storage_error(request: Request, error: Exception):
    return JSONResponse({"detail": "登录服务暂时不可用，请稍后重试。"}, status_code=503)


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    if (origin is not None and origin != request.app.state.origin) or (
        request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "请求来源无效。")


def unauthorized():
    return HTTPException(401, "请登录后继续。", headers={"WWW-Authenticate": "Bearer"})


def session_key(sid: str):
    return f"auth:session:{sid}"


def digest(secret: str):
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def refresh_cookie(request: Request):
    sid, _, secret = request.cookies.get(COOKIE, "").partition(".")
    if TOKEN_PART.fullmatch(sid) and TOKEN_PART.fullmatch(secret):
        return sid, digest(secret)
    return None


def cookie_options(request: Request):
    return {"path": AUTH_PATH, "httponly": True,
            "secure": request.app.state.secure_cookie, "samesite": "strict"}


def issue_tokens(request: Request, response: Response, user_id: str, sid: str,
                 secret: str, max_age: int):
    now = datetime.now(timezone.utc)
    access_token = jwt.encode(
        {"sub": user_id, "sid": sid, "iat": now, "iss": "game-platform-auth",
         "exp": now + timedelta(minutes=ACCESS_MINUTES)},
        request.app.state.jwt_secret,
        algorithm="HS256",
    )
    response.set_cookie(COOKIE, f"{sid}.{secret}", max_age=max_age, **cookie_options(request))
    response.headers["Cache-Control"] = "no-store"
    return AccessToken(access_token=access_token)


def token_claims(request: Request, credentials: HTTPAuthorizationCredentials | None):
    if not credentials:
        raise unauthorized()
    try:
        claims = jwt.decode(
            credentials.credentials, request.app.state.jwt_secret,
            algorithms=["HS256"], issuer="game-platform-auth",
            options={"require": ["sub", "sid", "iat", "iss", "exp"]},
        )
    except jwt.InvalidTokenError:
        raise unauthorized() from None
    if not isinstance(claims["sid"], str) or not TOKEN_PART.fullmatch(claims["sid"]):
        raise unauthorized()
    return claims


def authenticated_user_id(request: Request, credentials: Annotated[
    HTTPAuthorizationCredentials | None, Depends(bearer)
]):
    claims = token_claims(request, credentials)
    user_id = request.app.state.redis.hget(session_key(claims["sid"]), "user_id")
    if user_id != claims["sub"]:
        raise unauthorized()
    return user_id


@app.post(f"{AUTH_PATH}/register", status_code=201, dependencies=[Depends(require_same_origin)])
def register(body: Registration) -> User:
    user = User(id=str(uuid4()), email=body.email.casefold())
    password_hash = passwords.hash(body.password)
    try:
        with mysql() as connection, connection.cursor() as cursor:
            cursor.execute("INSERT INTO users (id, email, password_hash) VALUES (%s, %s, %s)",
                           (user.id, user.email, password_hash))
    except pymysql.IntegrityError as error:
        if error.args[0] == 1062:
            raise HTTPException(409, "此邮箱已注册，请直接登录。") from None
        raise
    return user


@app.post(f"{AUTH_PATH}/login", dependencies=[Depends(require_same_origin)])
def login(body: Credentials, request: Request, response: Response) -> AccessToken:
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT id, password_hash FROM users WHERE email = %s", (body.email.casefold(),))
        user = cursor.fetchone()
    try:
        passwords.verify(user["password_hash"] if user else dummy_hash, body.password)
    except VerifyMismatchError:
        raise HTTPException(401, "邮箱或密码不正确。") from None
    if not user:
        raise HTTPException(401, "邮箱或密码不正确。")

    sid = secrets.token_urlsafe(32)
    secret = secrets.token_urlsafe(32)
    key = session_key(sid)
    with request.app.state.redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, mapping={"user_id": user["id"], "refresh_token_hash": digest(secret)})
        pipe.expire(key, SESSION_SECONDS)
        pipe.execute()
    return issue_tokens(request, response, user["id"], sid, secret, SESSION_SECONDS)


@app.get(f"{AUTH_PATH}/me")
def me(response: Response, user_id: Annotated[str, Depends(authenticated_user_id)]) -> User:
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT id, email FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
    if not user:
        raise unauthorized()
    response.headers["Cache-Control"] = "no-store"
    return User(**user)


@app.post(f"{AUTH_PATH}/refresh", dependencies=[Depends(require_same_origin)])
def refresh(request: Request, response: Response) -> AccessToken:
    cookie = refresh_cookie(request)
    if not cookie:
        raise unauthorized()
    sid, current_hash = cookie
    secret = secrets.token_urlsafe(32)
    result = request.app.state.redis.eval(ROTATE, 1, session_key(sid), current_hash, digest(secret))
    if not result:
        raise unauthorized()
    user_id, remaining_ms = result
    return issue_tokens(request, response, user_id, sid, secret, (remaining_ms + 999) // 1000)


@app.post(f"{AUTH_PATH}/logout", status_code=204, dependencies=[Depends(require_same_origin)])
def logout(request: Request, response: Response, credentials: Annotated[
    HTTPAuthorizationCredentials | None, Depends(bearer)
]):
    redis = request.app.state.redis
    cookie = refresh_cookie(request)
    try:
        claims = token_claims(request, credentials)
    except HTTPException:
        claims = None
    if claims:
        redis.eval(REVOKE, 1, session_key(claims["sid"]), "user_id", claims["sub"])
    if cookie and (not claims or claims["sid"] != cookie[0]):
        redis.eval(REVOKE, 1, session_key(cookie[0]), "refresh_token_hash", cookie[1])
    response.delete_cookie(COOKIE, **cookie_options(request))
    response.headers["Cache-Control"] = "no-store"
