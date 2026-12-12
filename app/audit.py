# -*- coding: utf-8 -*-
"""
ثبت رویداد در لاگ: تابع record().

ویژگی‌ها:
  - هرگز خطا بالا نمی‌دهد؛ اگر ثبت لاگ شکست بخورد، کار اصلی خراب نمی‌شود.
  - لاگ در نشست جداگانه‌ی دیتابیس ثبت می‌شود (مستقل از تراکنش درخواست).
  - شعبه با نام استانداردِ جدول شعب ذخیره می‌شود.
"""
import datetime
import ipaddress
import logging

from fastapi import Request
from sqlalchemy import select

from . import config
from .db import SessionLocal
from .models import AuditLog
from .permissions import canonical_branch_name

logger = logging.getLogger('audit')

CATEGORY_AUTH = 'auth'
CATEGORY_MEMBER = 'member'
CATEGORY_TEACHER = 'teacher'
CATEGORY_STAFF = 'staff'
CATEGORY_CLASS = 'class'
CATEGORY_FINANCE = 'finance'
CATEGORY_FEEDBACK = 'feedback'
CATEGORY_SURVEY = 'survey'
CATEGORY_SETTINGS = 'settings'

STATUS_SUCCESS = 'success'
STATUS_FAILED = 'failed'
STATUS_BLOCKED = 'blocked'


def client_ip(request: Request | None):
    """آدرس IP درخواست (پشت پراکسی فقط با TRUST_PROXY_HEADER از X-Forwarded-For)."""
    if request is None:
        return None
    raw = ''
    if config.TRUST_PROXY_HEADER:
        raw = (request.headers.get('x-forwarded-for', '') or '').split(',')[0].strip()
    if not raw and request.client:
        raw = request.client.host or ''
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def actor_info(p):
    """(نام، سمت، شعبه) کاربر برای ثبت در لاگ؛ برای ناشناس رشته‌های خالی."""
    if p is None:
        return '', '', ''
    if p.employee is not None:
        branch = p.employee.branch or ''
        active = getattr(p, 'active_branch', None)
        if active and p.employee.role == 'مسئول آموزش':
            # مسئولِ چندشعبه‌ای: رویدادهایی که شعبه‌شان صریح داده نشده به نام «شعبه‌ی فعال» ثبت شوند (فقط اگر مجاز باشد)
            from .permissions import employee_branches, same_branch
            branch = next((b for b in employee_branches(p.employee) if same_branch(b, active)), branch)
        return p.employee.name, p.employee.role, branch
    if p.member is not None:
        name = f'{p.user.first_name} {p.user.last_name}'.strip() or p.user.username
        return name, 'دانش‌پژوه', p.member.branch or ''
    full = f'{p.user.first_name} {p.user.last_name}'.strip() or p.user.username
    return full, 'کاربر', ''


def _clip(value, size):
    return str(value if value is not None else '')[:size]


def _clean_changes(changes):
    cleaned = []
    for change in (changes or [])[:40]:
        cleaned.append({'field': _clip(change.get('field'), 80), 'old': _clip(change.get('old'), 300),
                        'new': _clip(change.get('new'), 300)})
    return cleaned


def record(request, category, action, summary, *, status=STATUS_SUCCESS, target_type='', target_id='',
           target_label='', branch=None, changes=None, identifier='', actor=None):
    """
    یک رویداد را در لاگ ثبت می‌کند (در صورت شکست None).
    actor: اگر ندهید، کاربر واردشده‌ی همین درخواست (request.state.principal) است.
    branch: شعبه‌ی مربوط به رویداد؛ اگر ندهید شعبه‌ی خودِ انجام‌دهنده.
    """
    try:
        user = actor if actor is not None else (getattr(request.state, 'principal', None) if request is not None else None)
        name, role, actor_branch = actor_info(user)
        branch_value = (branch or actor_branch or '').strip()
        with SessionLocal() as db:
            canonical = canonical_branch_name(db, branch_value) or branch_value
            row = AuditLog(
                category=category, action=_clip(action, 40), summary=_clip(summary, 300), status=status,
                actor_id=user.id if user is not None else None, actor_name=_clip(name, 150),
                actor_role=_clip(role, 40), branch=_clip(canonical, 100), target_type=_clip(target_type, 40),
                target_id=_clip(target_id, 40), target_label=_clip(target_label, 200),
                changes=_clean_changes(changes), identifier=_clip(identifier, 150), ip=client_ip(request),
                user_agent=_clip(request.headers.get('user-agent', '') if request is not None else '', 300),
            )
            db.add(row)
            db.commit()
            return row
    except Exception:
        logger.exception('ثبت رویداد در لاگ شکست خورد: %s / %s', category, action)
        return None


def record_dedup(request, category, action, summary, *, window_minutes=10, **kwargs):
    """مثل record()، ولی اگر همان رویداد در window_minutes دقیقه‌ی گذشته ثبت شده باشد، دوباره ثبت نمی‌کند."""
    try:
        since = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(minutes=window_minutes)
        with SessionLocal() as db:
            exists = db.scalars(select(AuditLog.id).where(
                AuditLog.category == category, AuditLog.action == _clip(action, 40),
                AuditLog.summary == _clip(summary, 300), AuditLog.identifier == _clip(kwargs.get('identifier', ''), 150),
                AuditLog.target_id == _clip(kwargs.get('target_id', ''), 40), AuditLog.created_at >= since).limit(1)).first()
        if exists:
            return None
    except Exception:
        logger.exception('بررسی تکراری‌بودن رویداد لاگ شکست خورد')
    return record(request, category, action, summary, **kwargs)
