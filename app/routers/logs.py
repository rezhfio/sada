# -*- coding: utf-8 -*-
"""
API خواندن لاگ (فقط مدیر کل و مسئول آموزش؛ مسئول فقط رویدادهای شعبه‌ی خودش):

  GET /api/logs/          فهرست صفحه‌بندی‌شده + شمارنده‌های هشدار (۲۴ ساعت گذشته)
  GET /api/logs/export/   همان فیلترها، به‌صورت فایل CSV (حداکثر ۵۰٬۰۰۰ ردیف)
فیلترها: category، status، action، class_id، q، date_from، date_to (شمسی)، page، page_size
لاگ فقط خواندنی است.
"""
import csv
import datetime
import io
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from ..auth import Principal
from ..common import TEHRAN
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..models import AuditLog, LoginThrottle
from ..permissions import ROLE_OFFICER, canonical_branch_name, officer_branch_name, require_manager, staff_role
from ..utils import jalali_to_gregorian, parse_jalali_date, to_english_digits
from .classmgmt_classes import _not_allowed
from .classmgmt_site import _utc_iso

router = APIRouter(prefix='/api/logs')

MAX_PAGE_SIZE = 200
EXPORT_LIMIT = 50000
# دسته‌ی قدیمیِ «مدرسین و کارکنان»: رکوردهای قدیمیِ مربوط به مدرس هنگام خواندن در دسته‌ی «مدرسین» حساب می‌شوند
LEGACY_TEACHER_ACTIONS = (
    'teacher_update', 'teacher_delete', 'teacher_permission_update',
    'applicant_create', 'applicant_update', 'applicant_delete', 'applicant_approve',
)
CATEGORY_LABELS = {
    'auth': 'ورود و خروج', 'member': 'اعضا', 'teacher': 'مدرسین', 'staff': 'کارکنان', 'class': 'کلاس و ثبت‌نام',
    'finance': 'امور مالی', 'feedback': 'انتقادات و پیشنهادات', 'survey': 'نظرسنجی', 'settings': 'تنظیمات',
}
STATUS_LABELS = {'success': 'موفق', 'failed': 'ناموفق', 'blocked': 'مسدود'}
# رویدادهایی که «بدون ورود» بودنشان طبیعی است؛ در هشدار «تغییر بدون ورود» شمرده نمی‌شوند
PUBLIC_ANONYMOUS_ACTIONS = ('applicant_create', 'class_enroll', 'enroll_rejected')


class _BadFilter(Exception):
    """فیلتر نامعتبر ← پاسخ ۴۰۰ (مثل ValidationError در DRF)."""

    def __init__(self, message):
        self.message = message


def effective_category(log):
    """دسته‌ی واقعیِ یک رکورد (با نگاشت رکوردهای قدیمی)."""
    if log.category == 'staff' and log.action in LEGACY_TEACHER_ACTIONS:
        return 'teacher'
    return log.category


def _jalali_to_utc(text, end_of_day):
    """تاریخ شمسی ← ابتدا/انتهای آن روز به وقت تهران، به‌صورت UTC بدون منطقه؛ نامعتبر = None."""
    parsed = parse_jalali_date(text, allow_future=True) if text else None
    if parsed is None:
        return None
    gy, gm, gd = jalali_to_gregorian(*parsed)
    day = datetime.datetime.combine(datetime.date(gy, gm, gd),
                                    datetime.time(23, 59, 59) if end_of_day else datetime.time(0, 0, 0))
    return day.replace(tzinfo=TEHRAN).astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _scope(db: Session, p: Principal):
    """شرط‌های دسترسی: مسئول آموزش فقط شعبه‌ی خودش را می‌بیند (None = هیچ)."""
    if staff_role(p) == ROLE_OFFICER:
        names = [canonical_branch_name(db, b) or (b or '').strip() for b in officer_scope(db, p)]
        names = [n for n in names if n]
        return [AuditLog.branch.in_(names)] if names else [AuditLog.id < 0]
    return []


def _digits_to_english(col):
    """عبارت SQL: ارقام فارسی و عربی ستون ← انگلیسی."""
    expr = col
    for i in range(10):
        expr = func.replace(expr, chr(0x06F0 + i), str(i))
        expr = func.replace(expr, chr(0x0660 + i), str(i))
    return expr


def _search_condition(q):
    """جستجوی متنی: ارقام فارسی/انگلیسی و جداکننده‌ی هزارگان و «ي/ك» یکسان دیده می‌شوند."""
    q = to_english_digits(q).replace('ي', 'ی').replace('ك', 'ک')
    numeric_only = re.fullmatch(r'[0-9\s,٬،]+', q) is not None
    plain_number = re.sub(r'[\s,٬،]', '', q) if numeric_only else ''
    summary_en = _digits_to_english(AuditLog.summary)
    conds = [
        summary_en.icontains(q, autoescape=True),
        _digits_to_english(AuditLog.target_label).icontains(q, autoescape=True),
        AuditLog.actor_name.icontains(q, autoescape=True), AuditLog.identifier.icontains(q, autoescape=True),
        AuditLog.ip.icontains(q, autoescape=True), AuditLog.action.icontains(q, autoescape=True),
    ]
    if plain_number:
        plain = func.replace(func.replace(func.replace(summary_en, '٬', ''), ',', ''), '،', '')
        conds.append(plain.icontains(plain_number, autoescape=True))
    return or_(*conds)


def _conditions(request: Request, db: Session, p: Principal):
    conds = _scope(db, p)
    params = request.query_params
    category = params.get('category')
    if category == 'teacher':
        conds.append(or_(AuditLog.category == 'teacher',
                         and_(AuditLog.category == 'staff', AuditLog.action.in_(LEGACY_TEACHER_ACTIONS))))
    elif category == 'staff':
        conds += [AuditLog.category == 'staff', AuditLog.action.not_in(LEGACY_TEACHER_ACTIONS)]
    elif category:
        conds.append(AuditLog.category == category)
    if params.get('status'):
        conds.append(AuditLog.status == params.get('status'))
    if params.get('action'):
        conds.append(AuditLog.action == params.get('action'))
    class_id = params.get('class_id')
    if class_id:
        conds += [AuditLog.target_type == 'کلاس', AuditLog.target_id == str(class_id)]
    q = (params.get('q') or '').strip()
    if q:
        conds.append(_search_condition(q))
    raw_from = (params.get('date_from') or '').strip()
    raw_to = (params.get('date_to') or '').strip()
    start = _jalali_to_utc(raw_from, end_of_day=False)
    end = _jalali_to_utc(raw_to, end_of_day=True)
    if raw_from and start is None:
        raise _BadFilter('تاریخ شروع نامعتبر است؛ یک تاریخ شمسی مثل ۱۴۰۵/۰۷/۱۰ وارد کنید.')
    if raw_to and end is None:
        raise _BadFilter('تاریخ پایان نامعتبر است؛ یک تاریخ شمسی مثل ۱۴۰۵/۰۷/۱۰ وارد کنید.')
    if start and end and start > end:
        raise _BadFilter('تاریخ شروع نباید بعد از تاریخ پایان باشد.')
    if start:
        conds.append(AuditLog.created_at >= start)
    if end:
        conds.append(AuditLog.created_at <= end)
    return conds


def _row(log):
    category = effective_category(log)
    return {
        'id': log.id, 'created_at': _utc_iso(log.created_at), 'category': category,
        'category_display': CATEGORY_LABELS.get(category, category), 'action': log.action, 'summary': log.summary,
        'status': log.status, 'status_display': STATUS_LABELS.get(log.status, log.status),
        'actor_name': log.actor_name, 'actor_role': log.actor_role, 'branch': log.branch,
        'target_type': log.target_type, 'target_label': log.target_label, 'changes': log.changes,
        'identifier': log.identifier, 'ip': log.ip, 'user_agent': log.user_agent,
    }


def _order():
    return (AuditLog.created_at.desc(), AuditLog.id.desc())


@router.get('/')
def log_list(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    try:
        conds = _conditions(request, db, p)
    except _BadFilter as e:
        return JSONResponse({'detail': e.message}, status_code=400)
    try:
        page = max(1, int(request.query_params.get('page', 1)))
        size = min(MAX_PAGE_SIZE, max(1, int(request.query_params.get('page_size', 50))))
    except ValueError:
        return JSONResponse({'detail': 'پارامتر صفحه‌بندی نامعتبر است.'}, status_code=400)
    total = db.scalar(select(func.count(AuditLog.id)).where(*conds)) or 0
    rows = [_row(l) for l in db.scalars(select(AuditLog).where(*conds).order_by(*_order())
                                        .offset((page - 1) * size).limit(size))]

    # شمارنده‌های هشدار ۲۴ ساعت گذشته (در محدوده‌ی دسترسی همین کاربر)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    since = now - datetime.timedelta(hours=24)
    scope = _scope(db, p) + [AuditLog.created_at >= since]

    def cnt(*extra):
        return db.scalar(select(func.count(AuditLog.id)).where(*scope, *extra)) or 0

    summary = {
        'failed_logins': cnt(AuditLog.category == 'auth', AuditLog.status == 'failed'),
        'lockouts': cnt(AuditLog.category == 'auth', AuditLog.status == 'blocked'),
        'anonymous_changes': cnt(AuditLog.actor_id.is_(None), AuditLog.actor_name == '', AuditLog.status == 'success',
                                 AuditLog.category != 'auth', AuditLog.action.not_in(PUBLIC_ANONYMOUS_ACTIONS)),
    }
    if staff_role(p) != ROLE_OFFICER:
        summary['unknown_attempts'] = db.scalar(select(func.count(LoginThrottle.id)).where(
            LoginThrottle.key.startswith('unknown:', autoescape=True), LoginThrottle.last_attempt_at >= since)) or 0
        summary['active_lockouts'] = db.scalar(select(func.count(LoginThrottle.id)).where(
            LoginThrottle.locked_until > now, LoginThrottle.key.not_like('otpreq:%', escape='\\'))) or 0
    return {'count': total, 'page': page, 'page_size': size, 'results': rows, 'summary': summary}


def _csv_safe(value):
    """جلوگیری از «تزریق فرمول» در اکسل: سلولی که با = + - @ (یا تب/ENTER) شروع شود با «'» شروع می‌شود."""
    text = '' if value is None else str(value)
    return "'" + text if text and text[0] in ('=', '+', '-', '@', '\t', '\r') else text


@router.get('/export/')
def log_export(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    try:
        conds = _conditions(request, db, p)
    except _BadFilter as e:
        return JSONResponse({'detail': e.message}, status_code=400)
    logs = db.scalars(select(AuditLog).where(*conds).order_by(*_order()).limit(EXPORT_LIMIT))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(['زمان', 'دسته', 'رویداد', 'وضعیت', 'انجام‌دهنده', 'سمت', 'شعبه', 'مورد', 'شناسه‌ی واردشده', 'IP', 'تغییرات'])
    for log in logs:
        changes = ' | '.join(
            f"{c.get('field', '')}: {c.get('old', '')} ← {c.get('new', '')}" if c.get('old')
            else f"{c.get('field', '')}: {c.get('new', '')}"
            for c in (log.changes or []))
        local = log.created_at.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN)
        writer.writerow([_csv_safe(cell) for cell in [
            local.strftime('%Y-%m-%d %H:%M:%S'), CATEGORY_LABELS.get(effective_category(log), log.category),
            log.summary, STATUS_LABELS.get(log.status, log.status), log.actor_name, log.actor_role, log.branch,
            log.target_label, log.identifier, log.ip or '', changes]])
    # BOM تا اکسل متن فارسی را درست باز کند
    response = Response('﻿' + buffer.getvalue(), media_type='text/csv; charset=utf-8')
    response.headers['Content-Disposition'] = 'attachment; filename="audit-log.csv"'
    # خودِ گرفتنِ خروجی هم در لاگ ثبت می‌شود
    filters = {k: v for k, v in dict(request.query_params).items() if v}
    audit_mod.record(request, 'settings', 'log_export', 'دریافت خروجی CSV از لاگ', target_type='لاگ',
                     changes=[{'field': 'فیلترها', 'old': '',
                               'new': ' | '.join(f'{k}={v}' for k, v in filters.items()) or 'بدون فیلتر'}])
    return response


@router.post('/')
@router.put('/')
@router.patch('/')
@router.delete('/')
@router.post('/export/')
@router.put('/export/')
@router.patch('/export/')
@router.delete('/export/')
def log_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)
