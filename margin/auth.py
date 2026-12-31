"""Local account authentication and email-based account recovery."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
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
            if existing["verified_at"] is None:
                self._send_token(existing["id"], "verify", normalized)
            return
        try:
            user_id = self.store.create_user(normalized, hash_password(password))
        except sqlite3.IntegrityError:
            if self.store.get_user_by_email(normalized):
                return
            raise
        self._send_token(user_id, "verify", normalized)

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
        if user["verified_at"] is None:
            raise AuthError(403, "Verify your email before signing in.")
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

    def verify_email(self, token: object) -> None:
        user_id = self.store.consume_auth_token(_digest(_token(token)), "verify")
        if user_id is None:
            raise AuthError(400, "This verification link is invalid or expired.")
        self.store.verify_user(user_id)

    def resend_verification(self, email: object, remote_addr: str) -> None:
        normalized = _email(email)
        if not self._rate_allowed("verify-ip", remote_addr, 5, 3600):
            raise AuthError(429, "Please wait before requesting another verification email.")
        user = self.store.get_user_by_email(normalized)
        if user and user["verified_at"] is None:
            self._send_token(user["id"], "verify", normalized)

    def request_password_reset(self, email: object, remote_addr: str) -> None:
        normalized = _email(email)
        if not self._rate_allowed("reset-ip", remote_addr, 5, 3600):
            raise AuthError(429, "Please wait before requesting another reset email.")
        user = self.store.get_user_by_email(normalized)
        if user and user["verified_at"] is not None:
            self._send_token(user["id"], "reset", normalized)

    def reset_password(self, token: object, password: object) -> None:
        password = _validate_password(password)
        user_id = self.store.consume_auth_token(_digest(_token(token)), "reset")
        if user_id is None:
            raise AuthError(400, "This password-reset link is invalid or expired.")
        self.store.update_password(user_id, hash_password(password))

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

    def _send_token(self, user_id: int, purpose: str, email: str) -> None:
        token = _random_token()
        expires_in = timedelta(hours=24 if purpose == "verify" else 1)
        self.store.create_auth_token(
            user_id,
            _digest(token),
            purpose,
            _iso_after(delta=expires_in),
        )
        public_url = os.environ.get("MARGIN_PUBLIC_URL", "").rstrip("/")
        if not public_url:
            raise AuthError(503, "Email delivery is not configured for this application.")
        query = "verify" if purpose == "verify" else "reset"
        subject = "Verify your Margin account" if purpose == "verify" else "Reset your Margin password"
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = _smtp_setting("MARGIN_SMTP_FROM")
        message["To"] = email
        message.set_content(
            f"Use this one-time link within {'24 hours' if purpose == 'verify' else '1 hour'}:\n\n"
            f"{public_url}/?{query}={quote(token)}\n\n"
            "If you did not request this, you can ignore this email."
        )
        _send_email(message)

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


def _send_email(message: EmailMessage) -> None:
    host = _smtp_setting("MARGIN_SMTP_HOST")
    try:
        port = int(os.environ.get("MARGIN_SMTP_PORT", "587"))
    except ValueError as exc:
        raise AuthError(503, "Email service configuration is invalid.") from exc
    if not 1 <= port <= 65535:
        raise AuthError(503, "Email service configuration is invalid.")
    username = _smtp_setting("MARGIN_SMTP_USERNAME")
    password = _smtp_setting("MARGIN_SMTP_PASSWORD")
    timeout = 15
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context()) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
                server.login(username, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise AuthError(503, "Email could not be sent. Check the email service configuration.") from exc


def _smtp_setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise AuthError(503, "Email delivery is not configured for this application.")
    return value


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


def _token(value: object) -> str:
    if not isinstance(value, str) or not 32 <= len(value) <= 128:
        raise AuthError(400, "This link is invalid or expired.")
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
