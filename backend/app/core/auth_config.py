import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit


LOOPBACK_ALIASES = {"localhost": "127.0.0.1", "127.0.0.1": "localhost"}


def loopback_alias(origin: str) -> str | None:
    """返回同协议、同端口的另一个回环主机写法。"""
    parts = urlsplit(origin)
    alias = LOOPBACK_ALIASES.get(parts.hostname or "")
    if alias is None:
        return None
    netloc = alias if parts.port is None else f"{alias}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def allowed_origins(canonical: str) -> frozenset[str]:
    """合并规范来源、额外列表和回环别名。"""
    configured = (
        item.strip().rstrip("/")
        for item in os.getenv("AUTH_ORIGINS", "").split(",")
    )
    origins = {canonical, *(item for item in configured if item)}
    aliases = {alias for item in origins if (alias := loopback_alias(item))}
    origins.update(aliases)
    return frozenset(origins)


@dataclass(frozen=True)
class AuthSettings:
    """应用启动时读取的会话和 Google 登录配置。"""

    jwt_secret: str = field(repr=False)
    origin: str
    origins: frozenset[str]
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)

    @property
    def secure_cookie(self) -> bool:
        """HTTPS 入口启用 Secure Cookie。"""
        return self.origin.startswith("https://")

    @classmethod
    def from_env(cls) -> "AuthSettings":
        """读取 Auth 环境变量并校验 JWT 密钥长度。"""
        secret = os.environ["AUTH_JWT_SECRET"]
        if len(secret.encode()) < 32:
            raise ValueError("AUTH_JWT_SECRET must be at least 32 bytes")
        origin = os.environ["AUTH_ORIGIN"].strip().rstrip("/")
        return cls(
            jwt_secret=secret,
            origin=origin,
            origins=allowed_origins(origin),
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", "").strip(),
        )


AUTH_PATH = "/api/auth"
CALLBACK_PATH = f"{AUTH_PATH}/google/callback"
