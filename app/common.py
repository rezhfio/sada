# -*- coding: utf-8 -*-
"""
ابزارهای مشترک همه‌ی ماژول‌ها (جایگزین بخش‌های مشترک DRF):
  - ApiError: خطای ۴xx با قالب JSON مثل DRF
  - Body: خواندن بدنه‌ی JSON یا multipart (همراه فایل)
  - Validator: اعتبارسنجی فیلدها با همان پیام‌های فارسی DRF
  - iso/ media_url / save_upload: خروجی تاریخ و فایل مثل جنگو
  - Audit: ثبت لاگ با «قبل و بعد» (جایگزین AuditedMixin)
  - Throttle ساده‌ی درون‌حافظه‌ای
"""
import datetime
import json
import math
from urllib.parse import quote
import os
import random
import re
import string
import threading
import time
from collections import defaultdict, deque
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import object_session

from . import audit as audit_mod
from .config import BASE_DIR

TEHRAN = ZoneInfo('Asia/Tehran')
MEDIA_ROOT = BASE_DIR / 'media'

MSG_REQUIRED = 'این مقدار لازم است.'
MSG_BLANK = 'این مقدار نباید خالی باشد.'
MSG_NULL = 'این مقدار نباید توهی باشد.'
MSG_NOFILE = 'فایلی ارسال نشده است.'
MSG_NOT_FILE = 'دیتای ارسال شده فایل نیست. encoding type فرم را چک کنید.'
MSG_NOT_FOUND = 'یافت نشد.'


class ApiError(Exception):
    """خطایی که مستقیم به پاسخ JSON تبدیل می‌شود."""

    def __init__(self, payload, status=400):
        self.payload = payload
        self.status = status


def detail_error(message, status=400):
    return ApiError({'detail': message}, status)


def not_found(model_name=None):
    """۴۰۴ مثل DRF: «No <Model> matches the given query.»"""
    if model_name:
        return ApiError({'detail': f'No {model_name} matches the given query.'}, 404)
    return ApiError({'detail': MSG_NOT_FOUND}, 404)


def forbidden(message='شما اجازه انجام این دستور را ندارید.'):
    return ApiError({'detail': message}, 403)


async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(exc.payload, status_code=exc.status)


# ---------------------------------------------------------------------------
# بدنه‌ی درخواست
# ---------------------------------------------------------------------------
class Upload:
    """فایل آپلودشده (محتوا در حافظه)."""

    def __init__(self, name, content, content_type=''):
        self.name = os.path.basename(name or '')
        self.content = content
        self.size = len(content)
        self.content_type = content_type

    def head(self, count=12):
        return self.content[:count]


class Body:
    """بدنه‌ی درخواست: data (دیکشنری مقادیر) و files (دیکشنری Upload)."""

    def __init__(self, data=None, files=None, is_form=False):
        self.data = data if isinstance(data, dict) else {}
        self.files = files or {}
        self.is_form = is_form
        self.valid_json = isinstance(data, dict)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def __contains__(self, key):
        return key in self.data or key in self.files


async def read_body(request: Request) -> Body:
    """وابستگی FastAPI: JSON یا multipart/form-urlencoded را می‌خواند."""
    ctype = (request.headers.get('content-type') or '').lower()
    if 'multipart/form-data' in ctype or 'application/x-www-form-urlencoded' in ctype:
        form = await request.form()
        data, files = {}, {}
        for key in form.keys():
            value = form.getlist(key)[-1]
            if hasattr(value, 'read'):
                content = await value.read()
                if value.filename or content:
                    files[key] = Upload(value.filename, content, getattr(value, 'content_type', ''))
            else:
                data[key] = value
        return Body(data, files, True)
    raw = await request.body()
    if not raw:
        return Body({}, {})
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise ApiError({'detail': 'JSON parse error - Expecting value'}, 400)
    if not isinstance(parsed, dict):
        raise ApiError({'non_field_errors': ['داده‌ی نامعتبر. انتظار می‌رفت dictionary باشد.']}, 400)
    return Body(parsed, {})


# ---------------------------------------------------------------------------
# اعتبارسنجی
# ---------------------------------------------------------------------------
_MISSING = object()


class Validator:
    """
    اعتبارسنجی مثل ModelSerializer در DRF.
      partial=True (PATCH): فیلدِ نیامده نادیده گرفته می‌شود.
    نتیجه در v.out (فقط فیلدهای ارسال‌شده) و خطاها در v.errors.
    """

    def __init__(self, body: Body, partial=False):
        self.body = body
        self.partial = partial
        self.out = {}
        self.errors = {}

    def _error(self, name, msg):
        self.errors.setdefault(name, []).append(msg)

    def _raw(self, name):
        if name in self.body.data:
            return self.body.data[name]
        return _MISSING

    def _missing(self, name, required):
        if required and not self.partial:
            self._error(name, MSG_REQUIRED)

    def char(self, name, *, required=True, allow_blank=False, max_length=None, allow_null=False,
             default=_MISSING, check=None):
        """
        رشته‌ی متنی. required=False یعنی فیلد اختیاری (مثل فیلدهای blank=True یا دارای پیش‌فرض).
        check: تابعی که مقدار را اعتبارسنجی/تبدیل می‌کند و ApiFieldError می‌دهد.
        """
        raw = self._raw(name)
        if raw is _MISSING:
            if required and not self.partial:
                self._error(name, MSG_REQUIRED)
            elif default is not _MISSING and not self.partial:
                self.out[name] = default
            return
        if raw is None:
            if allow_null:
                self.out[name] = None
            else:
                self._error(name, MSG_NULL)
            return
        if isinstance(raw, bool) or isinstance(raw, (list, dict)):
            self._error(name, 'یک رشته معتبر نیست.')
            return
        value = str(raw).strip()
        if value == '' and not allow_blank:
            self._error(name, MSG_BLANK)
            return
        if max_length is not None and len(value) > max_length:
            self._error(name, f'مطمعن شوید طول این مقدار بیشتر از {max_length} نیست.')
            return
        if check is not None:
            try:
                value = check(value)
            except FieldError as e:
                self._error(name, str(e))
                return
        self.out[name] = value

    def string_list(self, name, *, required=True, check=None):
        """لیست رشته‌ها: آرایه‌ی JSON یا (در multipart) رشته‌ی JSON."""
        raw = self._raw(name)
        if raw is _MISSING:
            if required and not self.partial:
                self._error(name, MSG_REQUIRED)
            return
        if raw is None:
            self._error(name, MSG_NULL)
            return
        value = raw
        if isinstance(raw, str) and self.body.is_form:
            if not raw.strip():
                value = []
            else:
                try:
                    value = json.loads(raw)
                except ValueError:
                    self._error(name, f'{name} باید یک آرایه یا رشته‌ی JSON معتبر باشد.')
                    return
                if not isinstance(value, list):
                    self._error(name, f'{name} باید یک آرایه باشد.')
                    return
        if check is not None:
            try:
                value = check(value)
            except FieldError as e:
                self._error(name, str(e))
                return
        self.out[name] = value

    def file(self, name, *, required=False, check=None):
        """فایل: از بخش files؛ اگر در JSON رشته آمد خطای «فایل نیست»؛ null (فقط JSON) = پاک‌کردن."""
        if name in self.body.files:
            upload = self.body.files[name]
            if check is not None:
                try:
                    check(upload)
                except FieldError as e:
                    self._error(name, str(e))
                    return
            self.out[name] = upload
            return
        if name in self.body.data:
            raw = self.body.data[name]
            if raw is None:
                if required:
                    self._error(name, MSG_NULL)
                else:
                    self.out[name] = None
            elif isinstance(raw, str) and raw == '' and self.body.is_form:
                # در فرم، فیلد فایلِ خالی یعنی فایلی انتخاب نشده
                if required and not self.partial:
                    self._error(name, MSG_NOFILE)
            else:
                self._error(name, MSG_NOT_FILE)
            return
        if required and not self.partial:
            self._error(name, MSG_NOFILE)

    def run(self, name, fn):
        """اجرای تابع اعتبارسنجی روی مقدارِ قبلاً خوانده‌شده‌ی name (اگر هست)."""
        if name in self.out and self.out[name] is not None:
            try:
                self.out[name] = fn(self.out[name])
            except FieldError as e:
                self._error(name, str(e))
                self.out.pop(name, None)

    def finish(self):
        if self.errors:
            raise ApiError(self.errors, 400)
        return self.out


class FieldError(Exception):
    """خطای یک فیلد (مثل serializers.ValidationError در validate_<field>)."""


# ---------------------------------------------------------------------------
# تاریخ و فایل
# ---------------------------------------------------------------------------
def iso(dt):
    """مثل DRF: تاریخ‌وساعتِ UTC ذخیره‌شده → ISO با وقت تهران (+03:30)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    text = dt.astimezone(TEHRAN).isoformat()
    return text[:-6] + 'Z' if text.endswith('+00:00') else text


def media_url(request: Request, name):
    """آدرس کامل فایل (مثل DRF: http://host/media/...)."""
    if not name:
        return None
    return str(request.base_url).rstrip('/') + '/media/' + quote(name.replace('\\', '/'), safe="/~!*()'")


def _valid_name(name):
    name = str(name).strip().replace(' ', '_')
    return re.sub(r'(?u)[^-\w.]', '', name)


def save_upload(upload: Upload, upload_to: str, max_length=100):
    """ذخیره‌ی فایل در media با همان قاعده‌ی نام‌گذاری جنگو؛ مسیر نسبی را برمی‌گرداند."""
    base = _valid_name(upload.name) or 'file'
    stem, ext = os.path.splitext(base)
    rel = f'{upload_to}{base}'
    folder = MEDIA_ROOT / upload_to
    folder.mkdir(parents=True, exist_ok=True)
    while (MEDIA_ROOT / rel).exists() or len(rel) > max_length:
        if len(rel) > max_length:
            stem = stem[:max(1, len(stem) - (len(rel) - max_length))]
        suffix = ''.join(random.choices(string.ascii_letters + string.digits, k=7))
        rel = f'{upload_to}{stem}_{suffix}{ext}'
        if len(rel) <= max_length and not (MEDIA_ROOT / rel).exists():
            break
    (MEDIA_ROOT / rel).write_bytes(upload.content)
    return rel


def delete_media(name):
    """حذف فایل از دیسک (بی‌صدا)."""
    if not name:
        return
    try:
        (MEDIA_ROOT / name).unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# لاگ با «قبل و بعد»
# ---------------------------------------------------------------------------
MASKED_VALUE = 'تغییر کرد'


def _display(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'بله' if value else 'خیر'
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value.isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def default_fk_text(obj, col, value):
    """نمایش مقدار کلید خارجی در لاگ: حساب کاربری → نام کاربری (مثل str(user) در جنگو)؛ بقیه همان شناسه."""
    try:
        target = next(iter(col.foreign_keys)).column.table.name
        if target == 'auth_user':
            from .models import User
            session = object_session(obj)
            user = session.get(User, value) if session is not None else None
            return user.username if user is not None else value
    except Exception:
        pass
    return value


def snapshot(obj, skip=(), mask=(), extra=None, fk_text=None):
    """(دیکشنری «عنوان فیلد ← مقدار»، مجموعه‌ی عنوان‌های پنهان‌شونده)."""
    data, masked = {}, set()
    # ترتیب فیلدها مثل تعریف مدل در جنگو (برای یکسان‌بودن ترتیبِ «قبل و بعد» در لاگ)
    for col in sorted(obj.__table__.columns, key=lambda c: c.info.get('pos', 999)):
        if col.primary_key or col.key in skip or col.info.get('auto'):
            continue
        label = col.info.get('label') or col.key
        value = getattr(obj, col.key, None)
        if col.foreign_keys and value is not None:
            value = (fk_text or default_fk_text)(obj, col, value)
        data[label] = _display(value)
        if col.key in mask:
            masked.add(label)
    for label, value in (extra or {}).items():
        data[label] = _display(value)
    return data, masked


def diff(before, after, masked):
    changes = []
    for label, new in after.items():
        old = before.get(label, '')
        if old == new:
            continue
        if label in masked:
            changes.append({'field': label, 'old': '', 'new': MASKED_VALUE})
        else:
            changes.append({'field': label, 'old': old, 'new': new})
    return changes


class Audit:
    """
    ثبت لاگِ یک عملیات (جایگزین AuditedMixin). الگو:
        a = Audit(request, 'settings', 'شعبه', label_field='name', branch_field='name')
        a.before(obj)                       # قبل از تغییر
        ... تغییر و commit ...
        a.update(db, obj, 'branch_update', 'ویرایش شعبه')
    """

    def __init__(self, request, category, type_label, *, label_field='name', branch_field='branch',
                 label_func=None, branch_func=None, skip=(), mask=(), extra_func=None, fk_text=None):
        self.request = request
        self.category = category
        self.type_label = type_label
        self.label_field = label_field
        self.branch_field = branch_field
        self.label_func = label_func
        self.branch_func = branch_func
        self.skip = skip
        self.mask = mask
        self.extra_func = extra_func
        self.fk_text = fk_text
        self._before = {}
        self._masked = set()
        self._label = ''
        self._branch = ''
        self._id = ''

    def _snap(self, obj):
        extra = self.extra_func(obj) if self.extra_func else {}
        return snapshot(obj, self.skip, self.mask, extra, self.fk_text)

    def label_of(self, obj):
        if self.label_func:
            return self.label_func(obj)
        value = getattr(obj, self.label_field, None)
        return str(value) if value else str(obj)

    def branch_of(self, obj):
        if self.branch_func:
            return self.branch_func(obj) or ''
        return getattr(obj, self.branch_field, '') or ''

    def before(self, obj):
        self._id = str(obj.id)
        self._before, self._masked = self._snap(obj)
        try:
            self._label, self._branch = self.label_of(obj), self.branch_of(obj)
        except Exception:
            self._label, self._branch = '', ''

    def _rec(self, code, label, target_label, branch, changes, target_id, summary=None):
        audit_mod.record(
            self.request, self.category, code, summary or (f'{label}: {target_label}' if target_label else label),
            target_type=self.type_label, target_id=target_id, target_label=target_label, branch=branch,
            changes=changes)

    def create(self, obj, code, label, summary=None, extra_changes=()):
        self._rec(code, label, self.label_of(obj), self.branch_of(obj), list(extra_changes), str(obj.id), summary)

    def update(self, db, obj, code, label, extra_changes=(), summary=None):
        """بعد از تغییر: اگر فیلدی واقعاً عوض شده باشد ثبت می‌شود."""
        try:
            db.refresh(obj)
        except Exception:
            pass
        after, _ = self._snap(obj)
        changes = diff(self._before, after, self._masked) + list(extra_changes)
        if not changes:
            return
        self._rec(code, label, self.label_of(obj), self.branch_of(obj), changes, self._id, summary)

    def delete(self, code, label, summary=None, branch=None):
        self._rec(code, label, self._label, self._branch if branch is None else branch, [], self._id, summary)


def password_change_changes(created):
    """مقدار رمز هرگز ثبت نمی‌شود، فقط این‌که تعیین/عوض شد."""
    return [{'field': 'رمز عبور', 'old': '', 'new': 'تعیین شد' if created else 'تغییر کرد'}]


# ---------------------------------------------------------------------------
# محدودیت تعداد (درون‌حافظه؛ مثل cache محلی DRF)
# ---------------------------------------------------------------------------
_hits = defaultdict(deque)
_lock = threading.Lock()


def throttle_hit(key, limit, window_seconds):
    """ثبت یک درخواست؛ اگر از حد گذشت، ثانیه‌های انتظار را برمی‌گرداند وگرنه None."""
    now = time.time()
    with _lock:
        q = _hits[key]
        while q and now - q[0] >= window_seconds:
            q.popleft()
        if len(q) >= limit:
            return max(1, math.ceil(window_seconds - (now - q[0])))
        q.append(now)
    return None


def throttled_error(wait):
    return ApiError({'detail': f'تعداد درخواست‌های شما محدود شده است. انتظار می‌رود در {wait} ثانیه در دسترس باشد.'}, 429)
