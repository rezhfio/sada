# -*- coding: utf-8 -*-
"""
API احراز هویت (همان آدرس‌ها و پاسخ‌های نسخه‌ی قبلی):

  GET  /api/auth/csrf/                           -> ساخت کوکی csrftoken
  POST /api/auth/login/                          -> ورود (نام کاربری + گذرواژه)
  POST /api/auth/logout/                         -> خروج
  GET  /api/auth/me/                             -> اطلاعات کاربر جاری
  POST /api/auth/forgot-password/request|confirm/          -> فراموشی رمز دانش‌پژوه (کد ملی + پیامک)
  POST /api/auth/teacher-forgot-password/request|confirm/  -> فراموشی رمز مدرس (موبایل + پیامک)
  POST /api/auth/otp-login/request|verify/                 -> ورود با رمز یکبارمصرف
"""
import datetime
import random

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, config, throttle
from ..auth import CSRF_COOKIE, SESSION_COOKIE, Principal, current_principal, load_principal, new_csrf
from ..db import get_db
from ..models import Employee, EmployeeOTPCode, Member, OTPCode, User
from ..permissions import ROLE_MANAGER, ROLE_OFFICER, STAFF_ROLES
from ..security import check_password, make_password, make_session
from ..sections import denied_permissions
from ..sms import send_sms

router = APIRouter(prefix='/api/auth', tags=['auth'])


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


async def _body(request: Request) -> dict:
    """بدنه‌ی JSON (یا فرم) درخواست؛ اگر نامعتبر بود دیکشنری خالی."""
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        try:
            return dict((await request.form()).items())
        except Exception:
            return {}


def _set_cookies(response, user_id=None, new_csrf_token=True):
    """کوکی نشست (HttpOnly) و کوکی csrftoken (قابل خواندن برای جاوااسکریپت)."""
    if user_id is not None:
        response.set_cookie(SESSION_COOKIE, make_session(user_id), max_age=config.SESSION_AGE, httponly=True,
                            samesite='lax', secure=config.COOKIE_SECURE, path='/')
    if new_csrf_token:
        response.set_cookie(CSRF_COOKIE, new_csrf(), max_age=365 * 24 * 3600, httponly=False, samesite='lax',
                            secure=config.COOKIE_SECURE, path='/')


def build_profile_payload(p: Principal) -> dict:
    """اطلاعات کاربر (و پروفایل دانش‌پژوه/مدرس) برای پاسخ API — دقیقاً مثل قبل."""
    user, member, employee = p.user, p.member, p.employee
    return {
        'id': user.id,
        'username': user.username,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'is_member': member is not None,
        'national_id': member.national_id if member else None,
        'membership_code': member.membership_code if member else None,
        'phone': member.phone if member else None,
        'province': member.province if member else None,
        'branch': member.branch if member else None,
        'father_name': member.father_name if member else None,
        'birth_date': member.birth_date if member else None,
        'is_employee': employee is not None,
        'employee_role': employee.role if employee else None,
        'employee_depts': (employee.depts or []) if employee else [],
        'employee_branch': employee.branch if employee else None,
        'employee_name': employee.name if employee else None,
        'employee_phone': employee.phone if employee else None,
        'denied_permissions': denied_permissions(p),
    }


def authenticate(db: Session, username: str, password: str):
    """
    بررسی نام کاربری/گذرواژه با دو روش (مثل بک‌اندهای قبلی):
      ۱) عضو: نام کاربری = کد ملی، گذرواژه = کد عضویت یا موبایل ثبت‌شده
      ۲) کاربر معمولی (مدرس/مدیر): نام کاربری + رمز هش‌شده
    برمی‌گرداند Principal یا None.
    """
    if not username or not password:
        return None
    member = db.scalars(select(Member).where(Member.national_id == username)).first()
    if member is not None:
        valid = password == member.membership_code or (member.phone and password == member.phone)
        if valid:
            u = db.get(User, member.user_id)
            if u is not None and u.is_active:
                return load_principal(db, u.id)
    user = db.scalars(select(User).where(User.username == username)).first()
    if user is not None and user.is_active and check_password(password, user.password):
        return load_principal(db, user.id)
    return None


def _disabled_reason(db: Session, username: str, password: str):
    """اگر گذرواژه درست است ولی حساب/شعبه غیرفعال است پیام مشخص می‌دهد (وگرنه None)."""
    from ..auth import branch_is_inactive_for
    user = db.scalars(select(User).where(User.username == username)).first()
    if user is None or not check_password(password, user.password):
        return None
    if not user.is_active:
        return 'حساب کاربری شما غیرفعال است. با مدیر کل تماس بگیرید.'
    emp = db.scalars(select(Employee).where(Employee.user_id == user.id)).first()
    if emp is not None and branch_is_inactive_for(db, emp):
        return 'شعبه‌ی شما غیرفعال است و امکان ورود وجود ندارد. با مدیر کل تماس بگیرید.'
    return None


def _login_response(db: Session, p: Principal, payload: dict) -> JSONResponse:
    """ورود واقعی: last_login به‌روز و کوکی‌ها ست می‌شوند."""
    p.user.last_login = _now()
    db.merge(p.user)
    db.commit()
    resp = JSONResponse(payload)
    _set_cookies(resp, user_id=p.user.id)
    return resp


@router.get('/csrf/')
def csrf():
    resp = JSONResponse({'detail': 'csrf cookie set'})
    _set_cookies(resp)
    return resp


@router.post('/login/')
async def login(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    login_type = (data.get('login_type') or '').strip()
    if not username or not password:
        return JSONResponse({'detail': 'نام کاربری و گذرواژه را وارد کنید.'}, status_code=400)

    ctx, blocked = throttle.guard(username)
    if blocked:
        return blocked

    p = authenticate(db, username, password)
    if p is None:
        disabled = _disabled_reason(db, username, password)
        if disabled:
            return JSONResponse({'detail': disabled}, status_code=403)
        # پیام یکسان برای «کاربر وجود ندارد» و «رمز اشتباه» (تدبیر امنیتی)
        return throttle.fail(request, ctx, 'login_failed', 'تلاش ناموفق برای ورود (نام کاربری یا گذرواژه اشتباه)',
                             'ورود ناموفق بود؛ نام کاربری یا گذرواژه را بررسی کنید.', 401)
    payload = build_profile_payload(p)

    def wrong_type(message, reason):
        name, role, branch = audit.actor_info(p)
        audit.record(request, audit.CATEGORY_AUTH, 'login_failed', f'ورود ناموفق: {reason}', status=audit.STATUS_FAILED,
                     target_type='حساب', target_label=f'{name} ({role})', branch=branch, identifier=ctx['identifier_log'], actor=None)
        return JSONResponse({'detail': message}, status_code=401)

    if login_type == 'teacher' and not payload['is_employee']:
        return wrong_type('این حساب، حساب مدرس نیست.', 'حساب غیرمدرس از صفحه‌ی مدرسین')
    if login_type == 'student' and not payload['is_member']:
        return wrong_type('این حساب، حساب دانش‌پژوه نیست.', 'حساب غیردانش‌پژوه از صفحه‌ی دانش‌پژوه')
    if login_type == 'staff' and payload.get('employee_role') not in list(STAFF_ROLES):
        return wrong_type('این حساب به پنل مدیریتی دسترسی ندارد.', 'حسابِ بدون دسترسی از صفحه‌ی ورود مدیریتی')

    type_label = {'staff': 'پنل مدیریتی', 'teacher': 'مدرس', 'student': 'دانش‌پژوه'}.get(login_type, 'سامانه')
    throttle.succeed(request, ctx, 'login_success', f'ورود موفق ({type_label})', p)
    return _login_response(db, p, payload)


@router.post('/logout/')
def logout(request: Request, p: Principal | None = Depends(current_principal)):
    if p is not None:
        audit.record(request, audit.CATEGORY_AUTH, 'logout', 'خروج از سامانه')
    resp = JSONResponse({'detail': 'خارج شدید.'})
    resp.delete_cookie(SESSION_COOKIE, path='/')
    return resp


@router.get('/me/')
def me(p: Principal | None = Depends(current_principal)):
    if p is None:
        return JSONResponse({'detail': 'وارد نشده‌اید.'}, status_code=401)
    return build_profile_payload(p)


# ---------------------------------------------------------------------------
# فراموشی رمز و ورود با رمز یکبارمصرف (دانش‌پژوه: کد ملی)
# ---------------------------------------------------------------------------
def _generate_and_send_otp(db: Session, national_id, purpose, message_template):
    """
    کد ۶ رقمی می‌سازد و پیامک می‌کند. عمداً همیشه پیام یکسان برمی‌گرداند (چه کد ملی پیدا شود چه نه) تا
    کسی نتواند با امتحان کدهای ملی بفهمد کدام‌ها ثبت شده‌اند.
    """
    member = db.scalars(select(Member).where(Member.national_id == national_id)).first()
    if member is not None and member.phone:
        code = f'{random.randint(0, 999999):06d}'
        db.add(OTPCode(member_id=member.id, code=code, purpose=purpose,
                       expires_at=_now() + datetime.timedelta(minutes=config.OTP_VALID_MINUTES)))
        db.commit()
        send_sms(member.phone, message_template.format(code=code))


def _otp_valid(otp) -> bool:
    return otp is not None and not otp.is_used and otp.expires_at > _now()


@router.post('/forgot-password/request/')
async def forgot_request(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    national_id = (data.get('national_id') or '').strip()
    if not national_id:
        return JSONResponse({'detail': 'کد ملی را وارد کنید.'}, status_code=400)
    blocked = throttle.otp_request_gate(request, national_id)
    if blocked:
        return blocked
    _generate_and_send_otp(db, national_id, 'reset', 'کد بازیابی رمز عبور سامانه سدا: {code}\nاین کد تا ۵ دقیقه معتبر است.')
    return {'detail': 'اگر این کد ملی در سامانه ثبت شده باشد، کد بازیابی برای شماره‌ی ثبت‌شده پیامک می‌شود.'}


@router.post('/forgot-password/confirm/')
async def forgot_confirm(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    national_id = (data.get('national_id') or '').strip()
    code = (data.get('code') or '').strip()
    new_password = data.get('new_password') or ''
    if not national_id or not code or not new_password:
        return JSONResponse({'detail': 'کد ملی، کد پیامکی و رمز عبور جدید را وارد کنید.'}, status_code=400)
    if len(new_password) < 4:
        return JSONResponse({'detail': 'رمز عبور جدید باید حداقل ۴ کاراکتر باشد.'}, status_code=400)
    ctx, blocked = throttle.guard(national_id)
    if blocked:
        return blocked
    member = db.scalars(select(Member).where(Member.national_id == national_id)).first()
    otp = None
    if member is not None:
        otp = db.scalars(select(OTPCode).where(OTPCode.member_id == member.id, OTPCode.purpose == 'reset',
                                               OTPCode.code == code, OTPCode.is_used.is_(False))
                         .order_by(OTPCode.created_at.desc())).first()
    if not _otp_valid(otp):
        return throttle.fail(request, ctx, 'reset_failed', 'تلاش ناموفق برای تغییر رمز با کد پیامکی',
                             'کد وارد‌شده نامعتبر یا منقضی‌شده است.', 400)
    otp.is_used = True
    user = db.get(User, member.user_id)
    user.password = make_password(new_password)
    db.commit()
    throttle.succeed(request, ctx, 'password_reset', 'رمز عبور با کد پیامکی تغییر کرد (دانش‌پژوه)', load_principal(db, user.id))
    return {'detail': 'رمز عبور با موفقیت تغییر کرد. حالا می‌توانید وارد شوید.'}


@router.post('/otp-login/request/')
async def otp_login_request(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    national_id = (data.get('national_id') or '').strip()
    if not national_id:
        return JSONResponse({'detail': 'کد ملی را وارد کنید.'}, status_code=400)
    blocked = throttle.otp_request_gate(request, national_id)
    if blocked:
        return blocked
    _generate_and_send_otp(db, national_id, 'login', 'کد ورود یکبارمصرف سامانه سدا: {code}\nاین کد تا ۵ دقیقه معتبر است.')
    return {'detail': 'اگر این کد ملی در سامانه ثبت شده باشد، کد ورود برای شماره‌ی ثبت‌شده پیامک می‌شود.'}


@router.post('/otp-login/verify/')
async def otp_login_verify(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    national_id = (data.get('national_id') or '').strip()
    code = (data.get('code') or '').strip()
    if not national_id or not code:
        return JSONResponse({'detail': 'کد ملی و کد پیامکی را وارد کنید.'}, status_code=400)
    ctx, blocked = throttle.guard(national_id)
    if blocked:
        return blocked
    member = db.scalars(select(Member).where(Member.national_id == national_id)).first()
    otp = None
    if member is not None:
        otp = db.scalars(select(OTPCode).where(OTPCode.member_id == member.id, OTPCode.purpose == 'login',
                                               OTPCode.code == code, OTPCode.is_used.is_(False))
                         .order_by(OTPCode.created_at.desc())).first()
    if not _otp_valid(otp):
        return throttle.fail(request, ctx, 'otp_login_failed', 'تلاش ناموفق برای ورود با کد پیامکی',
                             'کد وارد‌شده نامعتبر یا منقضی‌شده است.', 400)
    otp.is_used = True
    db.commit()
    p = load_principal(db, member.user_id)
    if p is None:
        return throttle.fail(request, ctx, 'otp_login_failed', 'تلاش ناموفق برای ورود با کد پیامکی',
                             'کد وارد‌شده نامعتبر یا منقضی‌شده است.', 400)
    throttle.succeed(request, ctx, 'login_success', 'ورود موفق با کد پیامکی (دانش‌پژوه)', p)
    return _login_response(db, p, build_profile_payload(p))


# ---------------------------------------------------------------------------
# فراموشی رمز مدرس (با موبایل). کوئری همیشه با role='مدرس' فیلتر می‌شود تا این مسیر عمومی
# نتواند رمز یک حساب مدیریتی با همان شماره را عوض کند.
# ---------------------------------------------------------------------------
def _find_teacher_by_phone(db: Session, phone):
    return db.scalars(select(Employee).where(Employee.phone == phone, Employee.role == 'مدرس',
                                             Employee.user_id.is_not(None))).first()


@router.post('/teacher-forgot-password/request/')
async def teacher_forgot_request(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    phone = (data.get('phone') or '').strip()
    if not phone:
        return JSONResponse({'detail': 'شماره موبایل را وارد کنید.'}, status_code=400)
    teacher = _find_teacher_by_phone(db, phone)
    tp = load_principal(db, teacher.user_id) if teacher is not None else None
    blocked = throttle.otp_request_gate(request, phone, user=tp)
    if blocked:
        return blocked
    if teacher is not None:
        code = f'{random.randint(0, 999999):06d}'
        db.add(EmployeeOTPCode(employee_id=teacher.id, code=code, purpose='reset',
                               expires_at=_now() + datetime.timedelta(minutes=config.OTP_VALID_MINUTES)))
        db.commit()
        send_sms(phone, f'کد بازیابی رمز عبور سامانه سدا: {code}\nاین کد تا ۵ دقیقه معتبر است.')
    return {'detail': 'اگر این شماره موبایل در سامانه ثبت شده باشد، کد بازیابی برایتان پیامک می‌شود.'}


@router.post('/teacher-forgot-password/confirm/')
async def teacher_forgot_confirm(request: Request, db: Session = Depends(get_db)):
    data = await _body(request)
    phone = (data.get('phone') or '').strip()
    code = (data.get('code') or '').strip()
    new_password = data.get('new_password') or ''
    if not phone or not code or not new_password:
        return JSONResponse({'detail': 'شماره موبایل، کد پیامکی و رمز عبور جدید را وارد کنید.'}, status_code=400)
    if len(new_password) < 4:
        return JSONResponse({'detail': 'رمز عبور جدید باید حداقل ۴ کاراکتر باشد.'}, status_code=400)
    employee = _find_teacher_by_phone(db, phone)
    ep = load_principal(db, employee.user_id) if employee is not None else None
    ctx, blocked = throttle.guard(phone, user=ep)
    if blocked:
        return blocked
    otp = None
    if employee is not None:
        otp = db.scalars(select(EmployeeOTPCode).where(EmployeeOTPCode.employee_id == employee.id,
                                                       EmployeeOTPCode.purpose == 'reset', EmployeeOTPCode.code == code,
                                                       EmployeeOTPCode.is_used.is_(False))
                         .order_by(EmployeeOTPCode.created_at.desc())).first()
    if not _otp_valid(otp):
        return throttle.fail(request, ctx, 'reset_failed', 'تلاش ناموفق برای تغییر رمز مدرس با کد پیامکی',
                             'کد وارد‌شده نامعتبر یا منقضی‌شده است.', 400)
    otp.is_used = True
    user = db.get(User, employee.user_id)
    user.password = make_password(new_password)
    db.commit()
    throttle.succeed(request, ctx, 'password_reset', 'رمز عبور با کد پیامکی تغییر کرد (مدرس)', load_principal(db, user.id))
    return {'detail': 'رمز عبور با موفقیت تغییر کرد. حالا می‌توانید وارد شوید.'}
