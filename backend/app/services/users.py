from dataclasses import dataclass
from uuid import uuid4

import jwt
from redis import Redis

from ..core.security import (
    SESSION_SECONDS, decode_access_token, generate_session_secret, hash_password, hash_session_secret, verify_password,
)
from ..repositories import users
from ..schemas.users import UserInfoResponse
from .exceptions import AuthenticationRequired, ServiceError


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


@dataclass(frozen=True, repr=False)
class SessionTokens:
    """签发 Cookie 与访问令牌所需的会话信息。"""

    user_id: str
    sid: str
    secret: str
    max_age: int


def register_user(email: str, password: str) -> UserInfoResponse:
    """规范化邮箱、哈希密码并创建站内用户。"""
    user = UserInfoResponse(id=str(uuid4()), email=email.casefold())
    if not users.create_user(user.id, user.email, hash_password(password)):
        raise ServiceError(409, "此邮箱已注册，请直接登录。")
    return user


def authenticate_user(email: str, password: str) -> str:
    """校验邮箱密码并返回站内用户 ID。"""
    user = users.get_user_by_email(email.casefold())
    if not verify_password(password, user.password_hash if user else None) or user is None:
        raise ServiceError(401, "邮箱或密码不正确。")
    return user.id


def get_user_info(user_id: str) -> UserInfoResponse:
    """从当前账号读取公开给本人使用的账号资料。"""
    user = users.get_user_by_id(user_id)
    if user is None:
        raise AuthenticationRequired()
    return UserInfoResponse(id=user.id, email=user.email)


def get_session_key(sid: str) -> str:
    """返回 Redis 会话键，兼容已签发的会话。"""
    return f"auth:session:{sid}"


def create_user_session(redis: Redis, user_id: str) -> SessionTokens:
    """创建 Redis 会话并设置绝对过期时间。"""
    sid, secret = generate_session_secret(), generate_session_secret()
    key = get_session_key(sid)
    with redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, mapping={"user_id": user_id, "refresh_token_hash": hash_session_secret(secret)})
        pipe.expire(key, SESSION_SECONDS)
        pipe.execute()
    return SessionTokens(user_id, sid, secret, SESSION_SECONDS)


def rotate_user_session(redis: Redis, sid: str, current_hash: str) -> SessionTokens:
    """原子轮换刷新凭据，并保留原会话的剩余有效期。"""
    secret = generate_session_secret()
    result = redis.eval(ROTATE, 1, get_session_key(sid), current_hash, hash_session_secret(secret))
    if not result:
        raise AuthenticationRequired()
    user_id, remaining_ms = result
    return SessionTokens(user_id, sid, secret, (remaining_ms + 999) // 1000)


def get_user_id_by_access_token(redis: Redis, token: str, jwt_secret: str) -> str:
    """验证访问 JWT 与当前 Redis 会话属于同一用户。"""
    try:
        user_id, sid = decode_access_token(token, jwt_secret)
    except jwt.InvalidTokenError:
        raise AuthenticationRequired() from None
    if redis.hget(get_session_key(sid), "user_id") != user_id:
        raise AuthenticationRequired()
    return user_id


def revoke_user_session(redis: Redis, token: str | None, cookie: tuple[str, str] | None, jwt_secret: str) -> None:
    """使用仍可验证的访问令牌或刷新 Cookie 撤销会话。"""
    claims = None
    if token:
        try:
            claims = decode_access_token(token, jwt_secret)
        except jwt.InvalidTokenError:
            pass
    if claims:
        user_id, sid = claims
        redis.eval(REVOKE, 1, get_session_key(sid), "user_id", user_id)
    if cookie and (not claims or cookie[0] != claims[1]):
        sid, secret_hash = cookie
        redis.eval(REVOKE, 1, get_session_key(sid), "refresh_token_hash", secret_hash)
