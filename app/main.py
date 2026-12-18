# -*- coding: utf-8 -*-
"""
نقطه‌ی شروع برنامه‌ی FastAPI سامانه‌ی سدا.

اجرا:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

import hmac
import time
from urllib.parse import unquote

from fastapi import Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .auth import CSRF_COOKIE, SESSION_COOKIE, load_principal
from .config import BASE_DIR, DEBUG
from .db import SessionLocal
from .permissions import ROLE_MANAGER, staff_role
from .common import ApiError, api_error_handler
from .routers import auth as auth_router
from .routers import calendar as calendar_router
from .routers import classmgmt_catalog as classmgmt_catalog_router
from .routers import classmgmt_classes as classmgmt_classes_router
from .routers import classmgmt_site as classmgmt_site_router
from .routers import classmgmt_student as classmgmt_student_router
from .routers import classmgmt_exams as classmgmt_exams_router
from .routers import classmgmt_reports as classmgmt_reports_router
from .routers import finance as finance_router
from .routers import logs as logs_router
from .routers import feedback as feedback_router
from .routers import verify as verify_router
from .routers import feedback_surveys as surveys_router
from .routers import core as core_router
from .routers import members as members_router
from .sections import blocked_message
from .security import read_session

app = FastAPI(title='سامانه‌ی سدا', docs_url='/api/docs' if DEBUG else None, redoc_url=None, openapi_url='/api/openapi.json' if DEBUG else None)

_UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}


def _load_user(uid):
    """بارگذاری کاربر جاری (در رشته‌ی جداگانه، چون دیتابیس همگام است)."""
    with SessionLocal() as db:
        return load_principal(db, uid)


def _calendar_status():
    from .term_access import calendar_status
    with SessionLocal() as db:
        return calendar_status(db)


# رفع خودکار محرومیت: هر درخواست API (حداکثر دقیقه‌ای یک بار) محرومیت‌های تمام‌شده را حذف می‌کند
_PURGE_INTERVAL = 60
_last_purge = [0.0]


def _purge_bans_quietly():
    try:
        from .ban_utils import purge_expired_bans
        purge_expired_bans()
    except Exception:   # هرگز نباید درخواست اصلی را خراب کند
        pass


@app.middleware('http')
async def api_guards(request: Request, call_next):
    """
    محافظ‌های مشترک مسیرهای /api/:
      ۱) شناسایی کاربر از کوکی نشست و ذخیره در request.state.principal
      ۲) CSRF برای درخواست‌های نوشتنِ کاربر واردشده (هدر X-CSRFToken = کوکی csrftoken)
      ۳) قفل «دسترسی‌های بسته‌شده» برای مسئول آموزش
    """
    path = request.url.path
    if path.startswith('/api/'):
        if time.monotonic() - _last_purge[0] > _PURGE_INTERVAL:
            _last_purge[0] = time.monotonic()
            await run_in_threadpool(_purge_bans_quietly)
        token = request.cookies.get(SESSION_COOKIE)
        uid = read_session(token) if token else None
        principal = await run_in_threadpool(_load_user, uid) if uid else None
        request.state.principal = principal
        if principal is not None:
            raw_active = request.headers.get('x-active-branch')
            principal.active_branch = unquote(raw_active) if raw_active else None
        if principal is not None and request.method in _UNSAFE:
            cookie = request.cookies.get(CSRF_COOKIE, '')
            header = request.headers.get('x-csrftoken', '')
            if not cookie or not header:
                return JSONResponse({'detail': 'CSRF Failed: CSRF token missing.'}, status_code=403)
            if not hmac.compare_digest(cookie, header):
                return JSONResponse({'detail': 'CSRF Failed: CSRF token from the \'X-Csrftoken\' HTTP header incorrect.'}, status_code=403)
        # قفل «تقویم منقضی»: مدیر کل تا ثبت تقویم سال جدید جز تقویم و ورود/خروج کاری نمی‌تواند بکند
        if staff_role(principal) == ROLE_MANAGER and not path.startswith(('/api/auth/', '/api/calendar/')):
            st = await run_in_threadpool(_calendar_status)
            if st['stale']:
                return JSONResponse({'detail': st['message'], 'code': 'calendar_stale',
                                     'current_year': st['current_year'], 'latest_year': st['latest_year']},
                                    status_code=403)
        message = blocked_message(principal, path, request.method)
        if message:
            return JSONResponse({'detail': message}, status_code=403)
    return await call_next(request)


app.add_exception_handler(ApiError, api_error_handler)


@app.exception_handler(StarletteHTTPException)
async def http_exc_handler(request: Request, exc: StarletteHTTPException):
    """پیام‌های خطای HTTP مثل DRF (۴۰۵ فارسی)."""
    if exc.status_code == 405:
        return JSONResponse({'detail': f'متد {request.method} مجاز نیست.'}, status_code=405,
                            headers=getattr(exc, 'headers', None))
    return await fastapi_http_exception_handler(request, exc)

app.include_router(auth_router.router)
app.include_router(core_router.router)
app.include_router(members_router.router)
app.include_router(calendar_router.router)
app.include_router(classmgmt_catalog_router.router)
app.include_router(classmgmt_classes_router.router)
app.include_router(classmgmt_site_router.router)
app.include_router(classmgmt_student_router.router)
app.include_router(classmgmt_exams_router.router)
app.include_router(classmgmt_reports_router.router)
app.include_router(finance_router.router)
app.include_router(logs_router.router)
app.include_router(surveys_router.router)
app.include_router(surveys_router.cert_router)
app.include_router(surveys_router.general_router)
app.include_router(feedback_router.router)
app.include_router(verify_router.router)

# نگاشت «مسیر تمیز» -> «فایل HTML» (همان نگاشت قبلی پروژه)
FRONTEND_ROUTES = {
    '': 'sada.html',
    'login': 'login.html',
    'panel': 'sada-admin.html',
    'officer-panel': 'sada-admin-officer.html',
    'teacher-login': 'teacher-login.html',
    'teacher-registration': 'teacher-registration.html',
    'hozori-courses': 'hozori-courses.html',
    'majazi-courses': 'majazi-courses.html',
    'certificate': 'certificate.html',
    'academic-calendar': 'academic-calendar.html',
    'feedback': 'feedback.html',
    'rules': 'rules.html',
    'teacher-profile': 'teacher-profile.html',
    'student-panel': 'student-panel.html',
    'verify': 'verify.html',
}


def _page(filename):
    """ساخت یک مسیر که فایل HTML ثابتی را برمی‌گرداند (نام فایل از همین کد می‌آید، نه از کاربر)."""
    def view():
        f = BASE_DIR / filename
        if not f.is_file():
            return Response(status_code=404)
        return HTMLResponse(f.read_text(encoding='utf-8'))
    return view


for _route, _file in FRONTEND_ROUTES.items():
    if _route == '':
        app.add_api_route('/', _page(_file), methods=['GET'], include_in_schema=False)
    else:
        # هم با اسلش آخر هم بدون آن
        app.add_api_route(f'/{_route}', _page(_file), methods=['GET'], include_in_schema=False)
        app.add_api_route(f'/{_route}/', _page(_file), methods=['GET'], include_in_schema=False)


# صفحه‌ی تأیید صحت گواهینامه با کد در آدرس (QR): /verify/<کد>
app.add_api_route('/verify/{code}', _page('verify.html'), methods=['GET'], include_in_schema=False)


@app.get('/favicon.ico', include_in_schema=False)
def favicon():
    icon = BASE_DIR / 'favicon.png'
    if not icon.is_file():
        return Response(status_code=204)
    return FileResponse(icon, media_type='image/png', headers={'Cache-Control': 'public, max-age=86400'})


@app.get('/api/health', include_in_schema=False)
def health():
    """بررسی زنده‌بودن برنامه و اتصال دیتابیس."""
    from sqlalchemy import text
    from .db import engine
    with engine.connect() as cx:
        cx.execute(text('select 1'))
    return {'status': 'ok'}


# فایل‌های آپلودی (عکس/رزومه‌ی متقاضیان)
_media = BASE_DIR / 'media'
_media.mkdir(exist_ok=True)
app.mount('/media', StaticFiles(directory=_media), name='media')
