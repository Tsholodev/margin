"""Local account authentication."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from urllib.parse import quote

from margin.store import Store

SESSION_COOKIE = "margin_session"
SESSION_DAYS = 14
TOKEN_BYTES = 32
PASSWORD_ITERATIONS = 600_000
EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$")


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class AuthService:
    def __init__(self, store: Store):
        self.store = store

    def register(self, email: object, password: object, remote_addr: str) -> None:
        if not self._rate_allowed("register-ip", remote_addr, 5, 3600):
            raise AuthError(429, "Too many sign-up attempts. Try again later.")
        normalized = _email(email)
        password = _validate_password(password)
        existing = self.store.get_user_by_email(normalized)
        if existing:
            return
        try:
            self.store.create_user(normalized, hash_password(password))
        except sqlite3.IntegrityError:
            if self.store.get_user_by_email(normalized):
                return
            raise

    def login(self, email: object, password: object, remote_addr: str, secure: bool) -> tuple[dict, str, str]:
        normalized = _email(email)
        if not self._rate_allowed("login-ip", remote_addr, 20, 900):
            raise AuthError(429, "Too many sign-in attempts. Try again in 15 minutes.")
        if not self._rate_allowed("login-email", normalized, 10, 900):
            raise AuthError(429, "Too many sign-in attempts. Try again in 15 minutes.")
        user = self.store.get_user_by_email(normalized)
        candidate = password if isinstance(password, str) and len(password) <= 256 else ""
        encoded = user["password_hash"] if user else DUMMY_PASSWORD_HASH
        password_matches = verify_password(candidate, encoded)
        if not user or not password_matches:
            raise AuthError(401, "Email or password is incorrect.")
        token = _random_token()
        csrf_token = _random_token()
        expires_at = _iso_after(days=SESSION_DAYS)
        self.store.create_session(
            user["id"], _digest(token), _digest(csrf_token), expires_at
        )
        return (
            {"id": user["id"], "email": user["email"]},
            csrf_token,
            self.session_cookie(token, secure, SESSION_DAYS * 24 * 60 * 60),
        )

    def session(self, cookie_header: str) -> tuple[dict | None, str | None]:
        token = _cookie_value(cookie_header)
        if not token:
            return None, None
        session = self.store.get_session(_digest(token))
        if not session:
            return None, None
        return session, token

    def rotate_csrf(self, token: str) -> str:
        csrf_token = _random_token()
        self.store.update_session_csrf(_digest(token), _digest(csrf_token))
        return csrf_token

    def csrf_valid(self, session: dict, token: str | None) -> bool:
        return bool(
            token
            and hmac.compare_digest(session["csrf_hash"], _digest(token))
        )

    def logout(self, token: str | None, secure: bool) -> str:
        if token:
            self.store.delete_session(_digest(token))
        return self.session_cookie("", secure, 0)

    @staticmethod
    def session_cookie(token: str, secure: bool, max_age: int) -> str:
        parts = [
            f"{SESSION_COOKIE}={quote(token, safe='')}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            f"Max-Age={max_age}",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def _rate_allowed(self, purpose: str, value: str, limit: int, window: int) -> bool:
        bucket = _digest(f"{purpose}:{value}")
        return self.store.allow_auth_attempt(bucket, limit, window)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "$".join(
        (
            "pbkdf2_sha256",
            str(PASSWORD_ITERATIONS),
            base64.urlsafe_b64encode(salt).decode("ascii"),
            base64.urlsafe_b64encode(derived).decode("ascii"),
        )
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            base64.urlsafe_b64decode(salt),
            int(iterations),
        )
        return hmac.compare_digest(
            base64.urlsafe_b64encode(actual).decode("ascii"),
            expected,
        )
    except (ValueError, TypeError):
        return False


DUMMY_PASSWORD_HASH = hash_password("not-a-real-user-password")


def _email(value: object) -> str:
    if not isinstance(value, str):
        raise AuthError(400, "Enter a valid email address.")
    normalized = value.strip().casefold()
    if len(normalized) > 254 or not EMAIL_PATTERN.fullmatch(normalized):
        raise AuthError(400, "Enter a valid email address.")
    return normalized


def _validate_password(value: object) -> str:
    if not isinstance(value, str) or len(value) < 12 or len(value) > 256:
        raise AuthError(400, "Use a password between 12 and 256 characters.")
    return value


def _random_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cookie_value(header: str) -> str | None:
    cookie = SimpleCookie()
    try:
        cookie.load(header)
    except CookieError:
        return None
    morsel = cookie.get(SESSION_COOKIE)
    return morsel.value if morsel else None


def _iso_after(days: int = 0, delta: timedelta | None = None) -> str:
    duration = delta if delta is not None else timedelta(days=days)
    return (datetime.now(timezone.utc) + duration).replace(microsecond=0).isoformat()
