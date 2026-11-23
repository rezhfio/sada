# -*- coding: utf-8 -*-
"""
امنیت: بررسی رمزهای ساخته‌شده توسط جنگو + نشست امضاشده در کوکی.
رمزهای فعلی کاربران (فرمت pbkdf2_sha256 جنگو) بدون تغییر کار می‌کنند.
"""
import base64
import hashlib
import hmac
import secrets
import time

from itsdangerous import BadSignature, URLSafeTimedSerializer

from .config import SECRET_KEY, SESSION_AGE

_signer = URLSafeTimedSerializer(SECRET_KEY, salt='sada-session')


def check_password(raw: str, encoded: str) -> bool:
    """بررسی رمز با فرمت جنگو: pbkdf2_sha256$تکرار$نمک$هش"""
    try:
        algo, iters, salt, hash_ = encoded.split('$', 3)
    except ValueError:
        return False
    if algo != 'pbkdf2_sha256':
        return False
    dk = hashlib.pbkdf2_hmac('sha256', raw.encode(), salt.encode(), int(iters))
    return hmac.compare_digest(base64.b64encode(dk).decode().strip(), hash_)


def make_password(raw: str, iterations: int = 1_000_000) -> str:
    """ساخت رمز هش‌شده با همان فرمت جنگو (برای ثبت/تغییر رمز)."""
    salt = secrets.token_urlsafe(12)
    dk = hashlib.pbkdf2_hmac('sha256', raw.encode(), salt.encode(), iterations)
    return f'pbkdf2_sha256${iterations}${salt}${base64.b64encode(dk).decode().strip()}'


def make_session(user_id: int) -> str:
    """مقدار کوکی نشست: شناسه‌ی کاربر + امضا + زمان."""
    return _signer.dumps({'uid': user_id})


def read_session(token: str):
    """شناسه‌ی کاربر از کوکی نشست؛ اگر نامعتبر یا منقضی بود None."""
    try:
        return _signer.loads(token, max_age=SESSION_AGE).get('uid')
    except BadSignature:
        return None


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)
