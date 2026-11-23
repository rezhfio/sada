# -*- coding: utf-8 -*-
"""
قفل موقت ورود: بعد از چند تلاش ناموفق پشت‌سرهم، «حساب» چند دقیقه مسدود می‌شود.

تصمیم‌های طراحی (مثل نسخه‌ی قبلی):
  - شمارنده روی «حساب» است، نه روی رشته‌ی واردشده.
  - برای نام‌های ناشناس هم شمارنده هست ولی در لاگ تک‌تک ثبت نمی‌شوند.
  - تلاش در زمان مسدودی شمرده/ثبت نمی‌شود؛ ورود موفق شمارنده را پاک می‌کند.
  - مسدودی فقط روی «حساب» است، نه IP.
"""
import datetime
import logging
import math
import random

from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select

from . import audit, config
from .db import SessionLocal
from .models import Employee, LoginThrottle, Member, User
from .utils import to_english_digits, to_persian_digits

logger = logging.getLogger('audit')


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def normalize_identifier(text):
    """شناسه‌ی واردشده را یکدست می‌کند (ارقام انگلیسی، بدون فاصله‌ی اضافه، حروف کوچک)."""
    return to_english_digits(text or '').strip().lower()[:150]


SECRET_IDENTIFIER_LABEL = 'کد عضویت (پنهان)'


def account_key(db, identifier):
    """(کلید حساب، آیا حساب واقعی است، Principal-like user_id|None). دانش‌پژوه: کد ملی/کد عضویت/موبایل؛ کارمند: نام کاربری یا موبایل مدرس."""
    from .auth import load_principal
    if not identifier:
        return 'unknown:', False, None
    member = db.scalars(select(Member).where(or_(Member.national_id == identifier, Member.membership_code == identifier,
                                                   Member.phone == identifier))).first()
    if member is not None:
        return f'member:{member.id}', True, load_principal(db, member.user_id)
    user = db.scalars(select(User).where(func.lower(User.username) == identifier)).first()
    if user is not None:
        return f'user:{user.id}', True, load_principal(db, user.id)
    employee = db.scalars(select(Employee).where(Employee.phone == identifier)).first()
    if employee is not None and employee.user_id:
        return f'user:{employee.user_id}', True, load_principal(db, employee.user_id)
    return f'unknown:{identifier}'[:170], False, None


def key_for_user(p):
    """کلید حساب برای کاربری که از قبل پیدا شده (دانش‌پژوه ← member، بقیه ← user)."""
    return f'member:{p.member.id}' if p.member is not None else f'user:{p.user.id}'


def blocked_seconds(key):
    """چند ثانیه‌ی دیگر این حساب مسدود است (۰ = مسدود نیست)."""
    with SessionLocal() as db:
        row = db.scalars(select(LoginThrottle).where(LoginThrottle.key == key)).first()
        if row is not None and row.locked_until is not None:
            remaining = (row.locked_until - _now()).total_seconds()
            if remaining > 0:
                return int(math.ceil(remaining))
    return 0


def register_failure(key, known, max_failures=None, window_minutes=None, lockout_minutes=None):
    """یک تلاش ناموفق را می‌شمارد؛ {'locked','attempts_left','block_seconds'} برمی‌گرداند."""
    max_failures = max_failures or config.LOGIN_MAX_FAILURES
    window_minutes = window_minutes or config.LOGIN_FAILURE_WINDOW_MINUTES
    lockout_minutes = lockout_minutes or config.LOGIN_LOCKOUT_MINUTES
    now = _now()
    with SessionLocal() as db:
        row = db.scalars(select(LoginThrottle).where(LoginThrottle.key == key).with_for_update()).first()
        created = row is None
        if created:
            row = LoginThrottle(key=key, last_attempt_at=now, known=known, fail_count=0)
            db.add(row)
        if row.window_started_at is None or now - row.window_started_at > datetime.timedelta(minutes=window_minutes):
            row.fail_count = 0
            row.window_started_at = now
        row.fail_count += 1
        row.last_attempt_at = now
        row.known = known
        locked = row.fail_count >= max_failures
        if locked:
            row.locked_until = now + datetime.timedelta(minutes=lockout_minutes)
            row.fail_count = 0
            row.window_started_at = None
        attempts_left = None if locked else max(0, max_failures - row.fail_count)
        if created and random.random() < 0.1:
            # شمارنده‌های قدیمی (بیش از ۲ روز بی‌فعالیت و بدون مسدودی) پاک می‌شوند
            from sqlalchemy import delete
            db.execute(delete(LoginThrottle).where(
                LoginThrottle.last_attempt_at < now - datetime.timedelta(days=2),
                or_(LoginThrottle.locked_until.is_(None), LoginThrottle.locked_until < now)))
        db.commit()
    return {'locked': locked, 'attempts_left': attempts_left, 'block_seconds': lockout_minutes * 60 if locked else 0}


def register_success(key):
    """ورود موفق: شمارنده‌ی تلاش‌های ناموفق آن حساب پاک می‌شود."""
    from sqlalchemy import delete
    with SessionLocal() as db:
        db.execute(delete(LoginThrottle).where(LoginThrottle.key == key))
        db.commit()


def blocked_message(seconds):
    minutes = max(1, int(math.ceil(seconds / 60)))
    return f'ورود به‌خاطر تلاش‌های ناموفق زیاد موقتاً مسدود است؛ {to_persian_digits(minutes, pad=0)} دقیقه دیگر دوباره تلاش کنید.'


def blocked_response(seconds):
    """پاسخ ۴۲۹ برای حسابِ مسدود."""
    return JSONResponse({'detail': blocked_message(seconds), 'blocked': True, 'retry_after_seconds': seconds}, status_code=429)


def _log_identifier(p, identifier):
    """شناسه‌ی واردشده برای لاگ؛ «کد عضویت» (که می‌تواند رمز باشد) هرگز ذخیره نمی‌شود."""
    member = p.member if p is not None else None
    if member is not None and member.membership_code and member.membership_code == identifier:
        return SECRET_IDENTIFIER_LABEL
    return identifier


def otp_blocked_message(seconds):
    minutes = max(1, int(math.ceil(seconds / 60)))
    return f'تعداد درخواست کد پیامکی زیاد بوده است؛ {to_persian_digits(minutes, pad=0)} دقیقه دیگر دوباره تلاش کنید.'


def otp_request_gate(request, raw_identifier, user=None):
    """
    محدودیت «درخواست کد پیامکی» برای هر حساب (جلوگیری از پیامک‌پرانی). رفتار برای شناسه‌ی ناشناس
    مثل حساب واقعی است. برمی‌گرداند: پاسخ ۴۲۹ (اگر محدود است) یا None.
    """
    identifier = normalize_identifier(raw_identifier)
    try:
        with SessionLocal() as db:
            if user is not None:
                base_key, known = key_for_user(user), True
            else:
                base_key, known, user = account_key(db, identifier)
        key = f'otpreq:{base_key}'[:170]
        seconds = blocked_seconds(key)
        if seconds:
            return JSONResponse({'detail': otp_blocked_message(seconds), 'blocked': True, 'retry_after_seconds': seconds}, status_code=429)
        result = register_failure(key, known, max_failures=config.OTP_MAX_REQUESTS + 1,
                                  window_minutes=config.OTP_REQUEST_WINDOW_MINUTES,
                                  lockout_minutes=config.OTP_REQUEST_BLOCK_MINUTES)
    except Exception:
        logger.exception('بررسی محدودیت درخواست کد پیامکی شکست خورد؛ بدون محدودیت ادامه می‌یابد')
        return None
    name, role, branch = audit.actor_info(user) if known else ('', '', '')
    if result['locked']:
        if known:
            audit.record(request, audit.CATEGORY_AUTH, 'otp_request_blocked',
                         f'درخواست‌های کد پیامکی «{name}» زیاد بود؛ تا {to_persian_digits(config.OTP_REQUEST_BLOCK_MINUTES, pad=0)} دقیقه ارسال کد محدود شد',
                         status=audit.STATUS_BLOCKED, target_type='حساب', target_label=f'{name} ({role})', branch=branch,
                         identifier=_log_identifier(user, identifier), actor=None)
        return JSONResponse({'detail': otp_blocked_message(result['block_seconds']), 'blocked': True,
                             'retry_after_seconds': result['block_seconds']}, status_code=429)
    if known:
        audit.record(request, audit.CATEGORY_AUTH, 'otp_request', 'درخواست کد پیامکی (ورود یا بازیابی رمز)',
                     target_type='حساب', target_label=f'{name} ({role})', branch=branch,
                     identifier=_log_identifier(user, identifier), actor=None)
    return None


def guard(raw_identifier, user=None):
    """
    قبل از بررسی رمز/کد صدا زده می‌شود. برمی‌گرداند (ctx, پاسخ_مسدودی_یا_None).
    اگر حساب از قبل پیدا شده (مثلاً مدرس با موبایل)، user را بدهید.
    """
    identifier = normalize_identifier(raw_identifier)
    try:
        with SessionLocal() as db:
            if user is not None:
                key, known = key_for_user(user), True
            else:
                key, known, user = account_key(db, identifier)
        is_secret = bool(user is not None and user.member is not None and user.member.membership_code
                         and user.member.membership_code == identifier)
        ctx = {'identifier': identifier, 'key': key, 'known': known, 'user': user,
               'identifier_log': SECRET_IDENTIFIER_LABEL if is_secret else identifier}
        seconds = blocked_seconds(key)
        return ctx, (blocked_response(seconds) if seconds else None)
    except Exception:
        # قفل موقت یک ویژگیِ کمکی است: اگر خودش خطا داد، ورود بدون قفل ادامه می‌یابد
        logger.exception('بررسی قفل موقت ورود شکست خورد؛ ورود بدون قفل ادامه می‌یابد')
        return {'identifier': identifier, 'key': None, 'known': False, 'user': user, 'identifier_log': identifier}, None


def fail(request, ctx, action, summary, base_message, status_code=401):
    """یک تلاش ناموفق را می‌شمارد و (برای حساب‌های واقعی) ثبت می‌کند؛ پاسخ خطا را می‌سازد."""
    if ctx.get('key') is None:
        return JSONResponse({'detail': base_message}, status_code=status_code)
    try:
        result = register_failure(ctx['key'], ctx['known'])
    except Exception:
        logger.exception('ثبت تلاش ناموفق ورود شکست خورد؛ ورود بدون قفل ادامه می‌یابد')
        return JSONResponse({'detail': base_message}, status_code=status_code)
    name, role, branch = audit.actor_info(ctx['user']) if ctx['known'] else ('', '', '')
    if ctx['known']:
        audit.record(request, audit.CATEGORY_AUTH, action, summary, status=audit.STATUS_FAILED, target_type='حساب',
                     target_label=f'{name} ({role})', branch=branch, identifier=ctx['identifier_log'], actor=None)
        if result['locked']:
            audit.record(request, audit.CATEGORY_AUTH, 'lockout',
                         f'حساب «{name}» به‌مدت {to_persian_digits(config.LOGIN_LOCKOUT_MINUTES, pad=0)} دقیقه مسدود شد (تلاش‌های ناموفق پشت‌سرهم)',
                         status=audit.STATUS_BLOCKED, target_type='حساب', target_label=f'{name} ({role})', branch=branch,
                         identifier=ctx['identifier_log'], actor=None)
    message = base_message
    if result['locked']:
        message = blocked_message(result['block_seconds'])
    elif result['attempts_left'] is not None and (config.LOGIN_MAX_FAILURES - result['attempts_left']) >= config.LOGIN_WARN_AFTER:
        message = (f'{base_message} (فقط {to_persian_digits(result["attempts_left"], pad=0)} تلاش دیگر باقی مانده است؛ '
                   f'بعد از آن حساب {to_persian_digits(config.LOGIN_LOCKOUT_MINUTES, pad=0)} دقیقه مسدود می‌شود.)')
    body = {'detail': message}
    if result['locked']:
        body.update({'blocked': True, 'retry_after_seconds': result['block_seconds']})
        return JSONResponse(body, status_code=429)
    if result['attempts_left'] is not None:
        body['attempts_left'] = result['attempts_left']
    return JSONResponse(body, status_code=status_code)


def succeed(request, ctx, action, summary, user, category=audit.CATEGORY_AUTH):
    """ورود/عملیات موفق: شمارنده پاک و رویداد موفق ثبت می‌شود."""
    try:
        if ctx.get('key') is not None:
            register_success(ctx['key'])
    except Exception:
        logger.exception('پاک‌کردن شمارنده‌ی ورود موفق شکست خورد')
    audit.record(request, category, action, summary, actor=user, identifier=ctx['identifier_log'])
