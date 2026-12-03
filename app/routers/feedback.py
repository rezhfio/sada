# -*- coding: utf-8 -*-
"""
انتقادات و پیشنهادات (feedback/views.py جنگو، بخش FeedbackViewSet):

  POST   /api/feedback/              ثبت (فقط دانش‌پژوهِ واردشده؛ ۱۰ مورد در ساعت)
  GET    /api/feedback/              فهرست (مدیر کل: همه؛ مسئول آموزش: فقط شعبه‌ی خودش)
  GET    /api/feedback/<id>/         جزئیات
  DELETE /api/feedback/<id>/         حذف
  POST   /api/feedback/<id>/reply/   ثبت (یا ویرایش) پاسخ + پیامک به فرستنده
توجه: این router باید «بعد از» router نظرسنجی‌ها در main.py بیاید، چون <id> هر آدرس تک‌بخشی را می‌گیرد.
"""
import datetime
import logging
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from ..auth import Principal, current_principal
from ..class_common import site_settings
from ..common import Body, FieldError, Validator, iso, not_found, read_body, throttle_hit, throttled_error
from ..db import get_db
from ..models import Feedback, Member, MemberBan, User, _now
from ..sections import can, require_perm
from ..permissions import (
    ROLE_MANAGER, ROLE_OFFICER, canonical_branch_name, require_staff, staff_role,
)
from ..sms import send_sms
from ..utils import to_english_digits
from .classmgmt_classes import _is_membership_valid, _not_allowed
from .classmgmt_site import _utc_iso
from .. import vfields

router = APIRouter(prefix='/api/feedback')
logger = logging.getLogger('sms')

MAX_MESSAGE_LENGTH = 2000
KIND_LABELS = {'complaint': 'انتقاد', 'suggestion': 'پیشنهاد', 'support': 'پشتیبانی'}
STATUS_LABELS = {'pending': 'بررسی نشده', 'answered': 'پاسخ داده شد'}
# کاراکترهای نامرئی رایج (نیم‌فاصله، علامت‌های جهت‌دهی متن، فاصله‌ی صفر و ...)
_INVISIBLE_RE = re.compile('[​-‏‪-‮⁦-⁩﻿ \\s]')


def _label(f: Feedback):
    """برچسب مورد در لاگ: «انتقاد شماره ۵»."""
    return f'{KIND_LABELS.get(f.kind, f.kind)} شماره {f.id}'


# ---------------------------------------------------------------------------
# خروجی
# ---------------------------------------------------------------------------
def feedback_out(db: Session, f: Feedback):
    """نمایش کامل یک مورد برای پنل (همراه اطلاعات فرستنده)."""
    member = db.get(Member, f.member_id) if f.member_id else None
    sender, sender_name = None, ''
    if member is not None:
        user = db.get(User, member.user_id)
        ban = db.scalars(select(MemberBan).where(MemberBan.member_id == member.id)).first()
        sender_name = f'{user.first_name} {user.last_name}'.strip()
        sender = {
            'first_name': user.first_name, 'last_name': user.last_name, 'father_name': member.father_name,
            'birth_date': member.birth_date, 'national_id': member.national_id,
            'membership_code': member.membership_code, 'phone': member.phone, 'province': member.province,
            'branch': member.branch, 'membership_since': _utc_iso(member.created_at),
            'card_expires_at': member.card_expires_at.isoformat() if member.card_expires_at else None,
            'is_membership_valid': _is_membership_valid(member), 'is_banned': ban is not None,
            'ban_reason': ban.reason if ban is not None else '', 'ban_by': ban.banned_by if ban is not None else '',
        }
    return {
        'id': f.id, 'kind': f.kind, 'kind_display': KIND_LABELS.get(f.kind, f.kind), 'phone': f.phone,
        'branch': f.branch, 'message': f.message, 'status': f.status,
        'status_display': STATUS_LABELS.get(f.status, f.status), 'replier_name': f.replier_name,
        'reply_text': f.reply_text, 'replied_at': iso(f.replied_at), 'created_at': iso(f.created_at),
        'sender_name': sender_name, 'sender': sender,
    }


def _scoped(db: Session, p: Principal):
    """مواردی که این کاربر حق دیدنشان را دارد (مسئول آموزش: فقط شعبه‌ی خودش؛ شعبه‌ی نامعتبر = هیچ)."""
    role = staff_role(p)
    rows = db.scalars(select(Feedback))
    if role == ROLE_MANAGER:
        return list(rows)
    if role == ROLE_OFFICER:
        branch = canonical_branch_name(db, p.employee.branch)
        return [f for f in rows if f.branch == branch] if branch else []
    return []


def _get_or_404(db: Session, p: Principal, pk):
    """مثل get_object: خارج از دسترسی یا نامعتبر ← ۴۰۴ (مسئول به پیام شعبه‌ی دیگر دسترسی ندارد)."""
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()          # شناسه‌ی غیرعددی: پیام عمومی «یافت نشد.»
    if abs(key) > 2147483647:
        raise not_found('Feedback')
    f = db.get(Feedback, key)
    if f is None or f not in _scoped(db, p):
        raise not_found('Feedback')
    return f


# دسترسی هر «نوع» پیام (مدیر کل می‌تواند جداگانه برای مسئول آموزش ببندد)
_KIND_PERM = {'complaint': 'fb.review.complaints', 'suggestion': 'fb.review.suggestions', 'support': 'support'}


def _require_kind(p: Principal, item: Feedback, action=''):
    base = _KIND_PERM.get(item.kind, 'support')
    require_perm(p, f'{base}.{action}' if action else base)


# ---------------------------------------------------------------------------
# پیامک پاسخ
# ---------------------------------------------------------------------------
def send_reply_sms(db: Session, item: Feedback):
    """پاسخ را به شماره‌ی فرستنده پیامک می‌کند؛ هیچ‌وقت خطا بالا نمی‌دهد."""
    member = db.get(Member, item.member_id) if item.member_id else None
    phone = item.phone or (member.phone if member else '') or ''
    if not phone:
        logger.info('پیامک پاسخ برای مورد %s ارسال نشد: شماره‌ای وجود ندارد.', item.id)
        return False
    text = (f'سامانه سدا - خانه کارگر\nپاسخ {KIND_LABELS.get(item.kind, item.kind)} شما:\n'
            f'{item.reply_text}\n{item.replier_name}')
    try:
        return bool(send_sms(phone, text))
    except Exception:
        logger.exception('ارسال پیامک پاسخ برای مورد %s با خطا مواجه شد.', item.id)
        return False


# ---------------------------------------------------------------------------
# ثبت
# ---------------------------------------------------------------------------
@router.post('/')
def feedback_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal | None = Depends(current_principal)):
    # محدودیت تعداد: ۱۰ مورد در ساعت برای هر کاربر (کاربر واردنشده: برای هر IP)
    ident = p.user.id if p is not None else (audit_mod.client_ip(request) or '')
    wait = throttle_hit(('feedback_submit', ident), 10, 3600)
    if wait is not None:
        raise throttled_error(wait)
    # ۱) بخش باید فعال باشد (درخواست «پشتیبانی» به این کلید وابسته نیست)
    if body.get('kind') != 'support' and not site_settings(db).feedback_enabled:
        return JSONResponse({'detail': 'ثبت انتقادات و پیشنهادات در حال حاضر غیرفعال است.'}, status_code=403)
    # ۲) کاربر باید وارد شده باشد
    if p is None:
        return JSONResponse({'detail': 'برای ثبت انتقاد یا پیشنهاد ابتدا وارد حساب کاربری خود شوید.'}, status_code=401)
    # ۳) و باید دانش‌پژوه باشد
    member = p.member
    if member is None:
        return JSONResponse({'detail': 'ثبت انتقاد و پیشنهاد فقط با حساب دانش‌پژوه امکان‌پذیر است.'}, status_code=403)

    def check_phone(value):
        cleaned = _INVISIBLE_RE.sub('', value).translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
        if not cleaned:
            return ''
        if not re.fullmatch(r'\d{10,12}', cleaned):
            raise FieldError('شماره تماس باید فقط عدد و بین ۱۰ تا ۱۲ رقم باشد.')
        return cleaned

    def check_branch(value):
        value = value.strip()
        if not value:
            raise FieldError('انتخاب شعبه الزامی است.')
        canonical = canonical_branch_name(db, value)
        if canonical is None:
            raise FieldError('شعبه‌ی انتخاب‌شده معتبر نیست.')
        return canonical

    v = Validator(body)
    vfields.choice(v, 'kind', ['complaint', 'suggestion', 'support'], required=True)
    v.char('phone', required=False, allow_blank=True, max_length=30, check=check_phone)
    v.char('branch', required=True, allow_blank=True, max_length=100, check=check_branch)
    v.char('message', required=True, max_length=MAX_MESSAGE_LENGTH)
    data = v.finish()
    # اگر شماره‌ای وارد نشده، شماره‌ی عضویت جایگزین می‌شود (برای پیامک پاسخ لازم است)
    phone = data.get('phone') or member.phone or ''
    item = Feedback(member_id=member.id, kind=data['kind'], phone=phone, branch=data['branch'],
                    message=data['message'], status='pending')
    db.add(item)
    db.commit()
    # در جنگو شناسه به لاگ نمی‌رسد (پاسخ id ندارد)؛ برچسب و شناسه‌ی مورد خالی ثبت می‌شود
    kind_raw = body.get('kind', '')
    audit_mod.record(request, 'feedback', 'feedback_create',
                     f'ثبت {"انتقاد" if kind_raw == "complaint" else "پیشنهاد"} جدید',
                     target_type='انتقاد/پیشنهاد', target_id='', target_label='',
                     branch=body.get('branch', '') or '', changes=[])
    return JSONResponse({'detail': 'پیام شما با موفقیت ثبت شد.'}, status_code=201)


# ---------------------------------------------------------------------------
# فهرست / جزئیات / حذف / پاسخ (فقط کارکنان آموزش)
# ---------------------------------------------------------------------------
@router.get('/')
def feedback_list(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    require_perm(p, *_KIND_PERM.values())
    visible = [f for f in _scoped(db, p) if can(p, _KIND_PERM.get(f.kind, 'support'))]
    rows = sorted(visible, key=lambda f: (f.created_at, f.id), reverse=True)
    return [feedback_out(db, f) for f in rows]


@router.get('/{pk}/')
def feedback_detail(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    item = _get_or_404(db, p, pk)
    _require_kind(p, item)
    return feedback_out(db, item)


@router.delete('/{pk}/')
def feedback_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    item = _get_or_404(db, p, pk)
    _require_kind(p, item, 'delete')
    label, branch, target_id = _label(item), item.branch or '', str(item.id)
    db.delete(item)
    db.commit()
    audit_mod.record(request, 'feedback', 'feedback_delete', f'حذف انتقاد/پیشنهاد: {label}',
                     target_type='انتقاد/پیشنهاد', target_id=target_id, target_label=label, branch=branch, changes=[])
    return Response(status_code=204)


@router.post('/{pk}/reply/')
def feedback_reply(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_staff)):
    item = _get_or_404(db, p, pk)
    _require_kind(p, item, 'reply')
    v = Validator(body)
    v.char('replier_name', required=True, max_length=100)
    v.char('reply_text', required=True, max_length=MAX_MESSAGE_LENGTH)
    data = v.finish()
    # پیامک فقط وقتی فرستاده می‌شود که متن پاسخ واقعاً تازه یا عوض‌شده باشد
    text_changed = item.reply_text != data['reply_text']
    branch = item.branch or ''
    item.replier_name = data['replier_name']
    item.reply_text = data['reply_text']
    item.replied_at = _now()
    item.status = 'answered'
    db.commit()
    if text_changed:
        send_reply_sms(db, item)
    label = _label(item)
    audit_mod.record(request, 'feedback', 'feedback_reply', f'پاسخ به انتقاد/پیشنهاد: {label}',
                     target_type='انتقاد/پیشنهاد', target_id=str(item.id), target_label=label, branch=branch, changes=[])
    return feedback_out(db, item)


@router.put('/')
@router.patch('/')
@router.delete('/')
@router.put('/{pk}/')
@router.patch('/{pk}/')
@router.post('/{pk}/')
@router.get('/{pk}/reply/')
@router.put('/{pk}/reply/')
@router.patch('/{pk}/reply/')
@router.delete('/{pk}/reply/')
def feedback_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)
