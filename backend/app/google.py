import base64
import hashlib
import json
from dataclasses import dataclass
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import jwt
from email_validator import validate_email


AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
CALLBACK_PATH = "/api/auth/google/callback"
FLOW_COOKIE = "google_login_state"
FLOW_SECONDS = 600


class GoogleLoginError(Exception):
    pass


@dataclass(frozen=True)
class GoogleLogin:
    client_id: str
    client_secret: str
    origin: str

    @property
    def redirect_uri(self):
        return self.origin + CALLBACK_PATH

    def authorization_url(self, state: str, nonce: str, verifier: str):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        return f"{AUTH_URL}?" + urlencode({
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.rstrip(b"=").decode("ascii"),
            "code_challenge_method": "S256",
        })

    def verified_identity(self, code: str, nonce: str, verifier: str, jwks: jwt.PyJWKClient):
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
