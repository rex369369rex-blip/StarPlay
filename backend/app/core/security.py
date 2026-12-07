import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError


ACCESS_MINUTES = 15
SESSION_SECONDS = 7 * 24 * 60 * 60
TOKEN_PART = re.compile(r"[A-Za-z0-9_-]{43}")
TOKEN_ISSUER = "game-platform-auth"

passwords = PasswordHasher()
dummy_hash = passwords.hash(secrets.token_urlsafe(32))


def hash_session_secret(secret: str) -> str:
    """将短期会话凭据转换为可安全存储的摘要。"""
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def generate_session_secret() -> str:
    """生成符合会话凭据格式的随机字符串。"""
    return secrets.token_urlsafe(32)


def hash_password(password: str) -> str:
    """使用 Argon2id 哈希待注册的密码。"""
    return passwords.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """验证密码，缺少密码哈希时执行同样的哈希校验以降低时序差异。"""
    try:
        passwords.verify(password_hash or dummy_hash, password)
    except VerifyMismatchError:
        return False
    return bool(password_hash)


def encode_access_token(user_id: str, sid: str, secret: str) -> str:
    """签发与 Redis 会话绑定的短期访问 JWT。"""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": user_id, "sid": sid, "iat": now, "iss": TOKEN_ISSUER,
         "exp": now + timedelta(minutes=ACCESS_MINUTES)},
        secret, algorithm="HS256",
    )


def decode_access_token(token: str, secret: str) -> tuple[str, str]:
    """验证 JWT 签名和声明，并返回用户 ID 和会话 ID。"""
    claims = jwt.decode(
        token, secret, algorithms=["HS256"], issuer=TOKEN_ISSUER,
        options={"require": ["sub", "sid", "iat", "iss", "exp"]},
    )
    sid = claims["sid"]
    if not isinstance(sid, str) or not TOKEN_PART.fullmatch(sid):
        raise jwt.InvalidTokenError("Invalid session ID")
    return claims["sub"], sid
