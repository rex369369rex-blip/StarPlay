import hashlib
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import jwt
import pika
import pymysql
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from redis import Redis
from redis.exceptions import RedisError

from .db import mysql
from .game_queue import publish_interaction
from .google import CALLBACK_PATH, FLOW_COOKIE, FLOW_SECONDS, JWKS_URL, GoogleLogin, GoogleLoginError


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    secret = os.environ["AUTH_JWT_SECRET"]
    if len(secret.encode()) < 32:
        raise ValueError("AUTH_JWT_SECRET must be at least 32 bytes")
    app.state.jwt_secret = secret
    app.state.origin = os.environ["AUTH_ORIGIN"].rstrip("/")
    app.state.secure_cookie = app.state.origin.startswith("https://")
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    app.state.google = GoogleLogin(client_id, client_secret, app.state.origin) if client_id and client_secret else None
    app.state.google_jwks = jwt.PyJWKClient(JWKS_URL, timeout=8)
    app.state.redis = Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True,
        socket_connect_timeout=5, socket_timeout=5,
    )
    try:
        app.state.redis.ping()
        with mysql() as connection, connection.cursor() as cursor:
            for schema in ("users.sql", "external_identities.sql"):
                cursor.execute(Path(__file__).with_name(schema).read_text(encoding="utf-8"))
            cursor.execute("""
                SELECT IS_NULLABLE FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'password_hash'
            """)
            if cursor.fetchone()["IS_NULLABLE"] == "NO":
                cursor.execute("ALTER TABLE users MODIFY password_hash VARCHAR(255) CHARACTER SET ascii NULL")
            for statement in Path(__file__).with_name("games.sql").read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    cursor.execute(statement)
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
    detail = ("邮箱格式无效或密码长度不符合要求。" if request.url.path.startswith(AUTH_PATH)
              else "请求内容格式或长度无效。")
    return JSONResponse({"detail": detail}, status_code=422)


@app.exception_handler(RedisError)
@app.exception_handler(pymysql.OperationalError)
async def storage_error(request: Request, error: Exception):
    service = "登录服务" if request.url.path.startswith(AUTH_PATH) else "作品服务"
    return JSONResponse({"detail": f"{service}暂时不可用，请稍后重试。"}, status_code=503)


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


def set_refresh_cookie(request: Request, response: Response, sid: str, secret: str, max_age: int):
    response.set_cookie(COOKIE, f"{sid}.{secret}", max_age=max_age, **cookie_options(request))
    response.headers["Cache-Control"] = "no-store"


def start_session(request: Request, user_id: str):
    sid = secrets.token_urlsafe(32)
    secret = secrets.token_urlsafe(32)
    key = session_key(sid)
    with request.app.state.redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, mapping={"user_id": user_id, "refresh_token_hash": digest(secret)})
        pipe.expire(key, SESSION_SECONDS)
        pipe.execute()
    return sid, secret


def issue_tokens(request: Request, response: Response, user_id: str, sid: str,
                 secret: str, max_age: int):
    now = datetime.now(timezone.utc)
    access_token = jwt.encode(
        {"sub": user_id, "sid": sid, "iat": now, "iss": "game-platform-auth",
         "exp": now + timedelta(minutes=ACCESS_MINUTES)},
        request.app.state.jwt_secret,
        algorithm="HS256",
    )
    set_refresh_cookie(request, response, sid, secret, max_age)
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
    password_hash = user["password_hash"] if user else None
    try:
        passwords.verify(password_hash or dummy_hash, body.password)
    except VerifyMismatchError:
        raise HTTPException(401, "邮箱或密码不正确。") from None
    if not password_hash:
        raise HTTPException(401, "邮箱或密码不正确。")

    sid, secret = start_session(request, user["id"])
    return issue_tokens(request, response, user["id"], sid, secret, SESSION_SECONDS)


def google_user_id(subject: str, email: str):
    with mysql() as connection, connection.cursor() as cursor:
        find_identity = "SELECT user_id FROM external_identities WHERE provider='google' AND subject=%s"
        cursor.execute(find_identity, (subject,))
        identity = cursor.fetchone()
        if identity:
            return identity["user_id"]

        user_id = str(uuid4())
        connection.begin()
        try:
            cursor.execute("INSERT INTO users (id, email) VALUES (%s, %s)", (user_id, email))
            cursor.execute("INSERT INTO external_identities (provider, subject, user_id) VALUES ('google', %s, %s)",
                           (subject, user_id))
            connection.commit()
        except pymysql.IntegrityError as error:
            connection.rollback()
            if error.args[0] != 1062:
                raise
            cursor.execute(find_identity, (subject,))
            identity = cursor.fetchone()
            return identity["user_id"] if identity else None
        return user_id


def google_redirect(request: Request, path: str):
    response = RedirectResponse(path, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })
    response.delete_cookie(FLOW_COOKIE, path=CALLBACK_PATH, httponly=True, samesite="lax",
                           secure=request.app.state.secure_cookie)
    return response


@app.get(f"{AUTH_PATH}/providers")
def providers(request: Request):
    return {"google": request.app.state.google is not None}


@app.get(f"{AUTH_PATH}/google/start")
def google_start(request: Request):
    google = request.app.state.google
    if google is None:
        return google_redirect(request, "/login?oauth=unavailable")
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    request.app.state.redis.setex(f"auth:google:{digest(state)}", FLOW_SECONDS, json.dumps([nonce, verifier]))
    response = RedirectResponse(google.authorization_url(state, nonce, verifier), status_code=303,
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    response.set_cookie(FLOW_COOKIE, state, max_age=FLOW_SECONDS, path=CALLBACK_PATH,
                        httponly=True, samesite="lax", secure=request.app.state.secure_cookie)
    return response


@app.get(CALLBACK_PATH)
def google_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    google = request.app.state.google
    browser_state = request.cookies.get(FLOW_COOKIE, "")
    if google is None or not TOKEN_PART.fullmatch(state) or not secrets.compare_digest(
        state.encode("ascii"), browser_state.encode("utf-8")
    ):
        return google_redirect(request, "/login?oauth=expired")
    flow = request.app.state.redis.getdel(f"auth:google:{digest(state)}")
    if not flow:
        return google_redirect(request, "/login?oauth=expired")
    if error or not code:
        return google_redirect(request, "/login?oauth=cancelled")
    nonce, verifier = json.loads(flow)
    try:
        subject, email = google.verified_identity(code, nonce, verifier, request.app.state.google_jwks)
    except GoogleLoginError:
        return google_redirect(request, "/login?oauth=failed")
    user_id = google_user_id(subject, email)
    if user_id is None:
        return google_redirect(request, "/login?oauth=email_in_use")
    sid, secret = start_session(request, user_id)
    response = google_redirect(request, "/create")
    set_refresh_cookie(request, response, sid, secret, SESSION_SECONDS)
    return response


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


GameSlug = Annotated[str, PathParam(max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
GameUser = Annotated[str, Depends(authenticated_user_id)]
GAME_FIELDS = """
    SELECT g.slug, g.title, g.author, g.description, g.cover_url, g.tags, g.published_at,
        (SELECT COUNT(*) FROM game_likes l WHERE l.game_slug=g.slug) AS like_count,
        EXISTS(SELECT 1 FROM game_likes l WHERE l.game_slug=g.slug AND l.user_id=%s) AS liked
    FROM games g WHERE g.status='published'
"""


class LikeCommand(BaseModel):
    id: UUID
    liked: bool


class CommentCommand(BaseModel):
    id: UUID
    content: Annotated[str, Field(min_length=1, max_length=500)]


def optional_user_id(request: Request, credentials: Annotated[
    HTTPAuthorizationCredentials | None, Depends(bearer)
]):
    return authenticated_user_id(request, credentials) if credentials else None


Viewer = Annotated[str | None, Depends(optional_user_id)]


def game_metadata(row):
    row["tags"] = json.loads(row["tags"])
    row["published_at"] = row["published_at"].replace(tzinfo=timezone.utc)
    row["liked"] = bool(row["liked"])
    return row


def published_game(slug, user_id=None):
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute(GAME_FIELDS + " AND g.slug=%s", (user_id, slug))
        row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "该作品不存在或暂未发布。")
    return game_metadata(row)


@app.get("/api/games")
def list_games(response: Response, user_id: Viewer):
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute(GAME_FIELDS + " ORDER BY g.published_at DESC, g.slug", (user_id,))
        rows = cursor.fetchall()
    response.headers["Cache-Control"] = "no-store"
    return [game_metadata(row) for row in rows]


@app.get("/api/games/{slug}")
def read_game(slug: GameSlug, response: Response, user_id: Viewer):
    response.headers["Cache-Control"] = "no-store"
    return published_game(slug, user_id)


@app.get("/api/games/{slug}/comments")
def read_comments(slug: GameSlug, response: Response, before: Annotated[
    int | None, Query(ge=1, le=18446744073709551615)
] = None):
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM games WHERE slug=%s AND status='published'", (slug,))
        if not cursor.fetchone():
            raise HTTPException(404, "该作品不存在或暂未发布。")
        query = """
            SELECT id, LEFT(user_id, 8) AS author_code, content, created_at
            FROM game_comments WHERE game_slug=%s
        """
        params = (slug,)
        if before is not None:
            query += " AND id < %s"
            params += (before,)
        cursor.execute(query + " ORDER BY id DESC LIMIT 21", params)
        rows = cursor.fetchall()
    response.headers["Cache-Control"] = "no-store"
    for row in rows:
        row["id"] = str(row["id"])
        row["author"] = f'玩家 {row.pop("author_code")}'
        row["created_at"] = row["created_at"].replace(tzinfo=timezone.utc)
    return {"items": rows[:20], "next_before": rows[19]["id"] if len(rows) > 20 else None}


def interaction_status(user_id, interaction_id):
    with mysql() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT status FROM game_interactions WHERE user_id=%s AND id=%s",
            (user_id, interaction_id),
        )
        row = cursor.fetchone()
    return row["status"] if row else "pending"


def enqueue_interaction(slug, user_id, interaction_id, kind, **values):
    published_game(slug)
    status = interaction_status(user_id, interaction_id)
    if status == "pending":
        try:
            publish_interaction({"id": interaction_id, "user_id": user_id, "slug": slug, "kind": kind, **values})
        except (pika.exceptions.AMQPError, OSError):
            raise HTTPException(503, "暂时无法确认提交，请重试。") from None
    return {"id": interaction_id, "status": status}


@app.put("/api/games/{slug}/like", status_code=202, dependencies=[Depends(require_same_origin)])
def set_game_like(slug: GameSlug, body: LikeCommand, user_id: GameUser):
    return enqueue_interaction(slug, user_id, str(body.id), "like", liked=body.liked)


@app.post("/api/games/{slug}/comments", status_code=202, dependencies=[Depends(require_same_origin)])
def add_game_comment(slug: GameSlug, body: CommentCommand, user_id: GameUser):
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "请输入评论内容。")
    return enqueue_interaction(slug, user_id, str(body.id), "comment", content=content)


@app.get("/api/game-interactions/{interaction_id}")
def read_interaction(interaction_id: UUID, response: Response, user_id: GameUser):
    response.headers["Cache-Control"] = "no-store"
    return {"id": str(interaction_id), "status": interaction_status(user_id, str(interaction_id))}
