# -*- coding: utf-8 -*-
"""تنظیمات برنامه — از متغیرهای محیطی / فایل .env خوانده می‌شود."""
import os
from pathlib import Path

# پوشه‌ی ریشه‌ی پروژه (صفحه‌های HTML کنار پوشه‌ی app قرار می‌گیرند)
BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env():
    """خواندن ساده‌ی فایل .env (بدون وابستگی اضافه)."""
    f = BASE_DIR / '.env'
    if not f.is_file():
        return
    for line in f.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

# آدرس اتصال PostgreSQL
DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql+psycopg://sada:sada@localhost:5432/sada')
# کلید امضای نشست/کوکی — حتماً در .env مقدار تصادفی بلند بگذارید
SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-insecure-change-me')
# کلید رمزنگاریِ «نسخه‌ی قابل‌نمایش رمز» کارکنان (کلید Fernet؛ با: python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())").
# اگر خالی باشد از SECRET_KEY مشتق می‌شود. این کلید را از دیتابیس جدا نگه دارید.
PASSWORD_VAULT_KEY = os.environ.get('PASSWORD_VAULT_KEY', '')
# آدرس عمومی سایت برای QR گواهینامه، مثلاً https://sada.example.ir (خالی = از آدرسی که درخواست از آن آمده)
PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', '').strip().rstrip('/')
# طول عمر نشست (ثانیه) — پیش‌فرض دو هفته مثل جنگو
SESSION_AGE = int(os.environ.get('SESSION_AGE', 14 * 24 * 3600))
# فقط روی HTTPS کوکی ارسال شود (در سرور واقعی True)
COOKIE_SECURE = os.environ.get('COOKIE_SECURE', 'false').lower() == 'true'
DEBUG = os.environ.get('DEBUG', 'false').lower() == 'true'

# ---- قفل موقت ورود و محدودیت درخواست کد پیامکی (همان مقدارهای قبلی) ----
LOGIN_MAX_FAILURES = int(os.environ.get('LOGIN_MAX_FAILURES', 5))              # حداکثر تلاش ناموفق قبل از مسدودی
LOGIN_FAILURE_WINDOW_MINUTES = int(os.environ.get('LOGIN_FAILURE_WINDOW_MINUTES', 15))
LOGIN_LOCKOUT_MINUTES = int(os.environ.get('LOGIN_LOCKOUT_MINUTES', 10))
LOGIN_WARN_AFTER = int(os.environ.get('LOGIN_WARN_AFTER', 3))                   # از چندمین تلاش، هشدار «تلاش باقی‌مانده»
OTP_MAX_REQUESTS = int(os.environ.get('OTP_MAX_REQUESTS', 3))
OTP_REQUEST_WINDOW_MINUTES = int(os.environ.get('OTP_REQUEST_WINDOW_MINUTES', 10))
OTP_REQUEST_BLOCK_MINUTES = int(os.environ.get('OTP_REQUEST_BLOCK_MINUTES', 10))
# اگر پشت nginx هستید و IP واقعی در X-Forwarded-For می‌آید، true کنید
TRUST_PROXY_HEADER = os.environ.get('LOGS_TRUST_PROXY_HEADER', 'false').lower() == 'true'
# مدت اعتبار کد پیامکی (دقیقه)
OTP_VALID_MINUTES = 5
