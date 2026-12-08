import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import jwt
from email_validator import validate_email
from redis import Redis

from ..core.auth_config import CALLBACK_PATH
from ..core.security import TOKEN_PART, generate_session_secret, hash_session_secret
from ..repositories.users import get_or_create_google_user_id


AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
FLOW_COOKIE = "google_login_state"
FLOW_SECONDS = 600


class GoogleLoginError(Exception):
    """Google 令牌交换或身份验证失败。"""


@dataclass(frozen=True)
class GoogleLogin:
    client_id: str
    client_secret: str
    origin: str

    @property
    def redirect_uri(self) -> str:
        """返回授权请求和令牌交换共用的回调地址。"""
        return self.origin + CALLBACK_PATH

    def get_authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        """生成带 OIDC nonce 和 PKCE 挑战的 Google 授权地址。"""
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        return f"{AUTH_URL}?" + urlencode({
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "prompt": "select_account",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.rstrip(b"=").decode("ascii"),
            "code_challenge_method": "S256",
        })

    def verify_google_identity(self, code: str, nonce: str, verifier: str, jwks: jwt.PyJWKClient) -> tuple[str, str]:
        """交换授权码并返回通过验证的 Google subject 和邮箱。"""
        payload = urlencode({
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
        }).encode("ascii")
        try:
            with urlopen(Request(TOKEN_URL, data=payload), timeout=8) as response:
                token = json.load(response)["id_token"]
            if not isinstance(token, str):
                raise GoogleLoginError
            signing_key = jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token, signing_key.key, algorithms=["RS256"], audience=self.client_id,
                issuer=("https://accounts.google.com", "accounts.google.com"),
                options={"strict_aud": True, "require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
            )
            subject = claims["sub"]
            if (claims["nonce"] != nonce or claims.get("email_verified") is not True
                    or ("azp" in claims and claims["azp"] != self.client_id)
                    or not subject or not subject.isascii() or len(subject) > 255):
                raise GoogleLoginError
            email = claims.get("email")
            if not isinstance(email, str):
                raise GoogleLoginError
            canonical_email = validate_email(email, check_deliverability=False).normalized.casefold()
            if len(canonical_email) > 254:
                raise GoogleLoginError
            return subject, canonical_email
        except (URLError, TimeoutError, ValueError, KeyError, TypeError, jwt.PyJWTError) as error:
            raise GoogleLoginError from error


class OAuthFlowError(Exception):
    """使用现有登录页可识别的错误代码终止 OAuth 流程。"""


def start_google_login(redis: Redis, google: GoogleLogin) -> tuple[str, str]:
    """保存一次性的 nonce 和 PKCE verifier，并返回授权地址与 state。"""
    state, nonce, verifier = generate_session_secret(), generate_session_secret(), generate_session_secret()
    redis.setex(f"auth:google:{hash_session_secret(state)}", FLOW_SECONDS, json.dumps([nonce, verifier]))
    return google.get_authorization_url(state, nonce, verifier), state


def complete_google_login(
    redis: Redis, google: GoogleLogin | None, jwks: jwt.PyJWKClient,
    state: str, browser_state: str, code: str, provider_error: str,
) -> str:
    """消费一次性授权状态，验证 Google 身份并解析站内账号。"""
    if google is None or not TOKEN_PART.fullmatch(state) or not secrets.compare_digest(
        state.encode("ascii"), browser_state.encode("utf-8"),
    ):
        raise OAuthFlowError("expired")
    flow = redis.getdel(f"auth:google:{hash_session_secret(state)}")
    if not flow:
        raise OAuthFlowError("expired")
    if provider_error or not code:
        raise OAuthFlowError("cancelled")
    nonce, verifier = json.loads(flow)
    try:
        subject, email = google.verify_google_identity(code, nonce, verifier, jwks)
    except GoogleLoginError:
        raise OAuthFlowError("failed") from None
    user_id = get_or_create_google_user_id(subject, email, str(uuid4()))
    if user_id is None:
        raise OAuthFlowError("email_in_use")
    return user_id
