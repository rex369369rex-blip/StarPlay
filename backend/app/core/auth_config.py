import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AuthSettings:
    """应用启动时读取的会话和 Google 登录配置。"""

    jwt_secret: str = field(repr=False)
    origin: str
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
        return cls(
            jwt_secret=secret,
            origin=os.environ["AUTH_ORIGIN"].rstrip("/"),
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", "").strip(),
        )


AUTH_PATH = "/api/auth"
CALLBACK_PATH = f"{AUTH_PATH}/google/callback"
