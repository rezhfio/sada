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

from cryptography.fernet import Fernet, InvalidToken

from .config import PASSWORD_VAULT_KEY, SECRET_KEY, SESSION_AGE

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


# ---------------------------------------------------------------------------
# نسخه‌ی قابل‌نمایش رمز (فقط برای مسئول آموزش و مدرس؛ مدیر کل می‌بیند)
# رمز اصلی همچنان فقط به‌صورت هش در auth_user.password نگهداری می‌شود؛ این یک نسخه‌ی جدا و رمزنگاری‌شده است.
# ---------------------------------------------------------------------------
def _vault():
    key = PASSWORD_VAULT_KEY.strip().encode() if PASSWORD_VAULT_KEY.strip() else \
        base64.urlsafe_b64encode(hashlib.sha256(('sada-vault|' + SECRET_KEY).encode()).digest())
    return Fernet(key)


def vault_encrypt(raw: str) -> str:
    return _vault().encrypt(raw.encode()).decode()


def vault_decrypt(token: str | None) -> str | None:
    """رمز واضح یا None (اگر ذخیره نشده یا کلید عوض شده باشد)."""
    if not token:
        return None
    try:
        return _vault().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


VAULT_EXCLUDED_ROLES = ('مدیر کل',)      # رمز مدیر کل هرگز نسخه‌ی قابل‌نمایش ندارد


def set_user_password(user, raw: str, vault: bool = False) -> None:
    """ثبت رمز (هش) و در صورت نیاز نسخه‌ی رمزنگاری‌شده‌ی قابل‌نمایش برای مدیر کل."""
    user.password = make_password(raw)
    user.password_vault = vault_encrypt(raw) if vault else None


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
