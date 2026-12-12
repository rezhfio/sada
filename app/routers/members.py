# -*- coding: utf-8 -*-
"""
API اعضا (دانش‌پژوهان) برای صفحه‌ی «اعضا» در پنل (همان members/views.py جنگو):

  GET   /api/members/?national_id=&membership_code=&first_name=&last_name=   جستجو (بدون فیلتر: لیست خالی)
  GET   /api/members/<id>/                                                     جزئیات
  PATCH /api/members/<id>/                                                     ویرایش اطلاعات
  POST  /api/members/<id>/ban/   ، POST /api/members/<id>/unban/               محرومیت
  POST  /api/members/verify/                                                   تأیید هویت (عمومی؛ ثبت‌نام دوره)
"""
import json
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import notify, throttle
from ..auth import Principal, current_principal
from ..ban_utils import ends_at_from_data, jalali_str, today
from ..common import ApiError, Audit, Body, FieldError, Validator, detail_error, forbidden, not_found, read_body
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..member_profile import member_missing_fields
from ..member_provinces import PROVINCES
from ..models import Class, Enrollment, Member, MemberBan, Seminar, SeminarEnrollment, User
from ..sections import require_perm
from ..permissions import (
    NOT_AUTH, ROLE_MANAGER, ROLE_OFFICER, canonical_branch_name, officer_branch_name, require_staff, same_branch, staff_role,
)
from ..services import ApprovalError, ensure_username_available
from ..utils import parse_jalali_date, to_english_digits

router = APIRouter(prefix='/api/members')


# ---------------------------------------------------------------------------
# خروجی
# ---------------------------------------------------------------------------
def _is_valid_membership(m: Member):
    """کارت عضویت معتبر است؟ (بدون تاریخ انقضا = معتبر؛ وگرنه تا همان روز)."""
    return m.card_expires_at is None or m.card_expires_at >= today()


def _ban_of(db: Session, m: Member):
    return db.scalars(select(MemberBan).where(MemberBan.member_id == m.id)).first()


def member_out(db: Session, m: Member):
    user = db.get(User, m.user_id)
    ban = _ban_of(db, m)
    return {
        'id': m.id, 'national_id': m.national_id, 'membership_code': m.membership_code, 'phone': m.phone,
        'province': m.province, 'branch': m.branch, 'first_name': user.first_name, 'last_name': user.last_name,
        'father_name': m.father_name, 'birth_date': m.birth_date,
        'card_expires_at': m.card_expires_at.isoformat() if m.card_expires_at else None,
        'is_membership_valid': _is_valid_membership(m),
        'is_banned': ban is not None,
        'ban_reason': ban.reason if ban else '',
        'ban_by': ban.banned_by if ban else '',
        # مثل جنگو: تاریخ (UTC) ثبت محرومیت
        'ban_since': jalali_str(ban.banned_at.date()) if ban else '',
        'ban_until': jalali_str(ban.ends_at) if ban else '',
        'missing_fields': member_missing_fields(m, user),
    }


def _member_name(m: Member):
    session_user = None
    from sqlalchemy.orm import object_session
    session = object_session(m)
    if session is not None:
        session_user = session.get(User, m.user_id)
    name = f'{session_user.first_name} {session_user.last_name}'.strip() if session_user else ''
    return name or m.national_id


def _member_audit(request, db):
    def extra(m):
        user = db.get(User, m.user_id)
        return {'نام': user.first_name, 'نام خانوادگی': user.last_name}
    return Audit(request, 'member', 'عضو', label_func=_member_name, skip=('user_id',), mask=('membership_code',),
                 extra_func=extra)


# ---------------------------------------------------------------------------
# دسترسی و محدوده‌ی مسئول آموزش
# ---------------------------------------------------------------------------
def _values_like(db: Session, column, branch):
    """مقادیر متمایز ستونِ شعبه که (با اختلاف نگارشی) همان شعبه‌ی branch هستند."""
    return [v for v in db.scalars(select(column).distinct()) if same_branch(v, branch)]


def _scoped_members(db: Session, p: Principal):
    """مسئول آموزش فقط اعضای شعبه‌ی خودش و دانش‌پژوهان کلاس/سمینارهای شعبه‌اش را می‌بیند."""
    q = select(Member).order_by(Member.id)
    scope = officer_scope(db, p)
    if scope is None:
        return q
    if not scope:
        return q.where(Member.id < 0)

    def like_all(column):
        return [v for b in scope for v in _values_like(db, column, b)]
    class_ids = select(Class.id).where(Class.branch.in_(like_all(Class.branch)))
    seminar_ids = select(Seminar.id).where(Seminar.branch.in_(like_all(Seminar.branch)))
    return q.where(or_(
        Member.branch.in_(like_all(Member.branch)),
        Member.id.in_(select(Enrollment.member_id).where(Enrollment.class_obj_id.in_(class_ids))),
        Member.id.in_(select(SeminarEnrollment.member_id).where(SeminarEnrollment.seminar_id.in_(seminar_ids))),
    ))


def _member_or_404(db: Session, p: Principal, pk):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    member = db.scalars(_scoped_members(db, p).where(Member.id == key)).first()
    if member is None:
        raise not_found('Member')
    return member


def _ban_actor_label(db, p: Principal):
    """«محروم‌شده توسط»: مدیر کل ← «مدیر کل»؛ مسئول آموزش ← «شعبه <نام شعبه>»."""
    role = staff_role(p)
    if role == ROLE_MANAGER:
        return 'مدیر کل'
    if role is not None:
        branch = officer_branch_name(db, p)
        return f'شعبه {branch}' if branch else 'مسئول آموزش'
    return ''


# ---------------------------------------------------------------------------
# جستجو و جزئیات
# ---------------------------------------------------------------------------
def _like(column, text):
    """جستجوی «شامل» بدون حساسیت به حروف، با خنثی‌کردن % و _ ."""
    escaped = text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return column.ilike(f'%{escaped}%', escape='\\')


@router.get('/')
def members_list(national_id: str = '', membership_code: str = '', first_name: str = '', last_name: str = '',
                 db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    national_id, membership_code = national_id.strip(), membership_code.strip()
    first_name, last_name = first_name.strip(), last_name.strip()
    # بدون هیچ فیلتری عمداً لیست خالی است تا کل فهرست اعضا اتفاقی دیده نشود
    if not any([national_id, membership_code, first_name, last_name]):
        return []
    q = _scoped_members(db, p)
    if national_id:
        q = q.where(Member.national_id == national_id)
    if membership_code:
        q = q.where(Member.membership_code == membership_code)
    if first_name or last_name:
        q = q.join(User, User.id == Member.user_id)
        if first_name:
            q = q.where(_like(User.first_name, first_name))
        if last_name:
            q = q.where(_like(User.last_name, last_name))
    return [member_out(db, m) for m in db.scalars(q)]


@router.post('/')
def members_create(p: Principal = Depends(require_staff)):
    # ساخت عضو از این مسیر مجاز نیست
    return JSONResponse({'detail': 'افزودن دانش‌پژوه از این پنل ممکن نیست.'}, status_code=405)


# مسیر ثابتِ verify باید قبل از «/{pk}/» ثبت شود
@router.post('/verify/')
def members_verify(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal | None = Depends(current_principal)):
    """تأیید هویت (کد ملی + کد عضویت) برای ویزارد ثبت‌نام و افزودن دستی به کلاس؛ عمومی."""
    national_id = str(body.get('national_id') or '').strip()
    membership_code = str(body.get('membership_code') or '').strip()
    if not national_id or not membership_code:
        return JSONResponse({'detail': 'کد ملی و کد عضویت لازم است.'}, status_code=400)

    # جفت غلط مثل ورود ناموفق شمرده می‌شود (مدیر/مسئولِ واردشده معاف است)
    ctx = None
    if staff_role(p) is None:
        ctx, blocked = throttle.guard(national_id)
        if blocked:
            return blocked

    member = db.scalars(select(Member).where(Member.national_id == national_id,
                                              Member.membership_code == membership_code)).first()
    if member is None:
        not_member = {'is_member': False, 'is_valid': False, 'is_banned': False, 'ban_reason': ''}
        if ctx is None:
            return not_member
        response = throttle.fail(request, ctx, 'identity_failed',
                                 'تلاش ناموفق برای تأیید هویت (کد ملی و کد عضویت نخواند)',
                                 'این کد ملی و کد عضویت در سامانه‌ی اعضا یافت نشد.', 200)
        if response.status_code == 200:
            data = json.loads(response.body)
            data.update(not_member)      # شکل پاسخ قبلی برای ویزارد حفظ می‌شود
            return data
        return response
    if ctx is not None:
        throttle.register_success(ctx['key'])
    ban = _ban_of(db, member)
    return {
        'is_member': True, 'is_valid': _is_valid_membership(member), 'is_banned': ban is not None,
        'ban_reason': ban.reason if ban else '', 'ban_until': jalali_str(ban.ends_at) if ban else '',
    }


@router.get('/{pk}/')
def members_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return member_out(db, _member_or_404(db, p, pk))


@router.put('/{pk}/')
@router.delete('/{pk}/')
def members_method_not_allowed(pk: str, request: Request, p: Principal = Depends(require_staff)):
    # مثل DRF: اول دسترسی، بعد «متد مجاز نیست»
    return JSONResponse({'detail': f'متد {request.method} مجاز نیست.'}, status_code=405)


# ---------------------------------------------------------------------------
# ویرایش اطلاعات
# ---------------------------------------------------------------------------
_FORBIDDEN_IN_NAME_RE = re.compile('[a-zA-Z0-9۰-۹٠-٩]')


def _check_name(value):
    if _FORBIDDEN_IN_NAME_RE.search(value):
        raise FieldError('فقط حروف فارسی مجاز است (حرف انگلیسی و عدد قبول نیست).')
    return re.sub(r'\s+', ' ', value)


def _check_father(value):
    return _check_name(value) if value else ''


def _check_birth(value):
    if not value:
        return ''
    parsed = parse_jalali_date(value)
    if parsed is None:
        raise FieldError('تاریخ تولد نامعتبر است (مثلاً ۱۳۷۰/۰۵/۱۲؛ تاریخ آینده هم قبول نیست).')
    return f'{parsed[0]:04d}/{parsed[1]:02d}/{parsed[2]:02d}'


def _unique_checker(db, member, column, pattern, bad_message, dup_message):
    def check(value):
        value = to_english_digits(value)
        if not re.fullmatch(pattern, value):
            raise FieldError(bad_message)
        if db.scalars(select(Member.id).where(column == value, Member.id != member.id)).first() is not None:
            raise FieldError(dup_message)
        return value
    return check


def _validate_member_update(db, member, body):
    def check_phone(value):
        value = to_english_digits(value)
        if not value:
            return None   # خالی = بدون شماره
        if not re.fullmatch(r'09\d{9}', value):
            raise FieldError('شماره موبایل باید مثل 09xxxxxxxxx (۱۱ رقم) باشد.')
        if db.scalars(select(Member.id).where(Member.phone == value, Member.id != member.id)).first() is not None:
            raise FieldError('این شماره موبایل برای عضو دیگری ثبت شده است.')
        return value

    def check_province(value):
        if value and value not in PROVINCES:
            raise FieldError('استان انتخاب‌شده معتبر نیست.')
        return value

    def check_branch(value):
        if not value:
            return ''
        canonical = canonical_branch_name(db, value)
        if canonical is None:
            raise FieldError('شعبه‌ی انتخاب‌شده معتبر نیست.')
        return canonical

    v = Validator(body, partial=True)
    v.char('first_name', max_length=150, required=False, check=_check_name)
    v.char('last_name', max_length=150, required=False, check=_check_name)
    v.char('father_name', max_length=100, required=False, allow_blank=True, check=_check_father)
    v.char('birth_date', max_length=20, required=False, allow_blank=True, check=_check_birth)
    v.char('national_id', max_length=30, required=False, check=_unique_checker(
        db, member, Member.national_id, r'\d{10}', 'کد ملی باید دقیقاً ۱۰ رقم باشد.',
        'این کد ملی برای عضو دیگری ثبت شده است.'))
    v.char('membership_code', max_length=30, required=False, check=_unique_checker(
        db, member, Member.membership_code, r'\d{14}', 'کد عضویت باید دقیقاً ۱۴ رقم باشد.',
        'این کد عضویت برای عضو دیگری ثبت شده است.'))
    v.char('phone', max_length=30, required=False, allow_blank=True, check=check_phone)
    v.char('province', max_length=100, required=False, allow_blank=True, check=check_province)
    v.char('branch', max_length=100, required=False, allow_blank=True, check=check_branch)
    out = v.finish()
    # check_phone برای مقدار خالی None برمی‌گرداند؛ Validator آن را نگه می‌دارد
    return out


@router.patch('/{pk}/')
def members_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal = Depends(require_staff)):
    member = _member_or_404(db, p, pk)
    audit = _member_audit(request, db)
    audit.before(member)
    data = _validate_member_update(db, member, body)
    if any(k in data and data[k] != getattr(member, k) for k in ('national_id', 'membership_code')):
        require_perm(p, 'hr.members.edit.identity')
    if staff_role(p) == ROLE_OFFICER:
        data.pop('branch', None)          # شعبه‌ی عضو را فقط مدیر کل تغییر می‌دهد
    user = db.get(User, member.user_id)

    if 'first_name' in data:
        user.first_name = data.pop('first_name')
    if 'last_name' in data:
        user.last_name = data.pop('last_name')
    # نام کاربریِ ورود همان کد ملی است؛ با عوض شدن کد ملی، همگام می‌شود
    new_nid = data.get('national_id')
    if new_nid and new_nid != member.national_id:
        try:
            ensure_username_available(db, new_nid, exclude_user_pk=user.id)
        except ApprovalError as e:
            db.rollback()
            raise ApiError({'national_id': str(e)}, 400)
        user.username = new_nid
    for field, value in data.items():
        setattr(member, field, value)
    db.commit()
    audit.update(db, member, 'member_update', 'ویرایش اطلاعات عضو')
    return member_out(db, member)


# ---------------------------------------------------------------------------
# محرومیت
# ---------------------------------------------------------------------------
@router.post('/{pk}/ban/')
def members_ban(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(current_principal)):
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    member = _member_or_404(db, p, pk)
    audit = _member_audit(request, db)
    audit.before(member)
    reason = body.get('reason', '')
    if staff_role(p) is None:
        # مدرس مستقیم محروم نمی‌کند؛ محرومیتِ غیبت هنگام ثبت «عدم حضور» خودکار انجام می‌شود
        raise forbidden('شما اجازه‌ی محروم‌کردن این دانش‌پژوه را ندارید.')
    try:
        ends_at = ends_at_from_data(body.data)
    except ValueError as exc:
        return JSONResponse({'detail': str(exc)}, status_code=400)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ban = _ban_of(db, member)
    if ban is None:
        ban = MemberBan(member_id=member.id, reason=reason, banned_by=_ban_actor_label(db, p), ends_at=ends_at,
                        banned_at=now)
        db.add(ban)
    else:
        ban.reason, ban.banned_by, ban.ends_at, ban.banned_at = reason, _ban_actor_label(db, p), ends_at, now
    notify.ban_notice(db, ban)      # اعلان «محروم شدید» در پنل دانش‌پژوه (مثل سیگنال جنگو)
    db.commit()
    shown = reason or 'بدون دلیل'
    # (در لاگ، ثبتِ یک «عملیات» بدون تغییر فیلد؛ متد delete فقط همین را ثبت می‌کند)
    audit.delete('member_ban', 'اعمال محرومیت', summary=f'اعمال محرومیت: {_member_name(member)} — دلیل: {shown}')
    return member_out(db, member)


@router.post('/{pk}/unban/')
def members_unban(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    member = _member_or_404(db, p, pk)
    audit = _member_audit(request, db)
    audit.before(member)
    ban = _ban_of(db, member)
    if ban is not None:
        db.delete(ban)
        notify.unban_notice(db, member.id)
    db.commit()
    audit.delete('member_unban', 'برداشتن محرومیت')
    return member_out(db, member)
