# -*- coding: utf-8 -*-
"""
دسترسی‌های مشترک: «مدیر کل»، «مسئول آموزش» و «مدرس».

قاعده‌ی کلی امنیت:
  - هر مسیر «نوشتن» فقط برای کاربر واردشده با سمت مناسب باز است (به‌جز فرم عمومی همکاری مدرس و
    ثبت‌نام/تأیید هویت دانش‌پژوه).
  - هر مسیر «خواندن» با اطلاعات شخصی فقط برای کارکنان یا خودِ صاحب اطلاعات است.
"""
import re

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Principal, current_principal
from .db import get_db
from .models import Branch

ROLE_MANAGER = 'مدیر کل'
ROLE_OFFICER = 'مسئول آموزش'
ROLE_TEACHER = 'مدرس'
STAFF_ROLES = (ROLE_MANAGER, ROLE_OFFICER)

NOT_AUTH = 'اطلاعات برای اعتبارسنجی ارسال نشده است.'
FORBIDDEN = 'شما اجازه انجام این دستور را ندارید.'


def staff_role(p: Principal | None):
    """سمت مدیریتی کاربر: «مدیر کل»، «مسئول آموزش» یا None (فقط از روی رکورد نیروی انسانی)."""
    if p is None:
        return None
    if p.employee is not None and p.employee.role in STAFF_ROLES:
        return p.employee.role
    return None


def teacher_employee(p: Principal | None):
    """نیروی انسانیِ «مدرس» متصل به کاربر، یا None."""
    if p is not None and p.employee is not None and p.employee.role == ROLE_TEACHER:
        return p.employee
    return None


def member_of(p: Principal | None):
    """دانش‌پژوه (Member) متصل به کاربر، یا None."""
    return p.member if p is not None else None


# ---------------------------------------------------------------------------
# نام شعبه: یکدست‌سازی و محدودکردن «مسئول آموزش» به شعبه‌ی خودش
# ---------------------------------------------------------------------------
_INVISIBLE_RE = re.compile('[​-‏‪-‮⁦-⁩﻿]')


def normalize_branch(text):
    """نام را برای مقایسه یکدست می‌کند (ی/ک فارسی، نیم‌فاصله، فاصله‌های تکراری)."""
    text = _INVISIBLE_RE.sub('', text or '')
    text = text.replace('ي', 'ی').replace('ك', 'ک').replace('‌', ' ')
    return re.sub(r'\s+', ' ', text).strip().lower()


def same_branch(a, b):
    """آیا دو نام شعبه (با تفاوت‌های نگارشی) یکی هستند؟ نام خالی هرگز برابر نیست."""
    na, nb = normalize_branch(a), normalize_branch(b)
    return bool(na) and na == nb


def canonical_branch_name(db: Session, text):
    """نام استانداردِ شعبه (مطابق جدول Branch) یا None اگر چنین شعبه‌ای نیست."""
    wanted = normalize_branch(text)
    if not wanted:
        return None
    for name in db.scalars(select(Branch.name)):
        if normalize_branch(name) == wanted:
            return name
    return None


def employee_branches(employee):
    """شعبه‌ی خودِ کارمند + شعب اضافی‌ای که مدیر کل داده (بدون تکرار؛ شعبه‌ی خودش اول)."""
    out = []
    extra = employee.extra_branches if isinstance(employee.extra_branches, list) else []
    for raw in [employee.branch] + extra:
        raw = raw.strip() if isinstance(raw, str) else ''
        if raw and not any(same_branch(raw, x) for x in out):
            out.append(raw)
    return out


def officer_branches(db: Session, p: Principal | None):
    """نام استانداردِ همه‌ی شعب مجازِ مسئول آموزش (شعبه‌ی خودش اول)؛ برای غیرمسئول []."""
    if staff_role(p) != ROLE_OFFICER:
        return []
    out = []
    for raw in employee_branches(p.employee):
        name = canonical_branch_name(db, raw)
        # شعبه‌ی اضافیِ حذف‌شده نادیده گرفته می‌شود؛ شعبه‌ی خودِ مسئول مثل قبل (حتی بدون ردیف Branch) می‌ماند
        if name or same_branch(raw, p.employee.branch):
            out.append(name or raw)
    return out


def officer_branch_name(db: Session, p: Principal | None):
    """
    نام استانداردِ شعبه‌ای که مسئول آموزش «الان» رویش کار می‌کند؛ برای غیرمسئول None.
    مسئولِ چندشعبه‌ای شعبه‌ی فعال را با هدر X-Active-Branch می‌فرستد (p.active_branch) و فقط وقتی پذیرفته
    می‌شود که جزو شعب مجازش باشد؛ در غیر این صورت (یا بدون هدر) همان شعبه‌ی خودش.
    """
    if staff_role(p) != ROLE_OFFICER:
        return None
    allowed = officer_branches(db, p)
    active = (getattr(p, 'active_branch', None) or '').strip()
    if active:
        for name in allowed:
            if same_branch(name, active):
                return name
    return allowed[0] if allowed else ''


def officer_scope(db: Session, p: Principal | None):
    """
    دامنه‌ی دسترسیِ شعبه‌ایِ کاربر: مدیر کل ← None (بدون محدودیت)؛ مسئول آموزش ← فهرست شعب مجازش
    (شعبه‌ی خودش + شعب اضافی؛ ممکن است خالی باشد). فهرست‌ها و بررسیِ «این مورد مال شعبه‌ی مجاز است؟» با همین می‌آید.
    """
    return officer_branches(db, p) if staff_role(p) == ROLE_OFFICER else None


def branch_allowed(scope, branch):
    """scope از officer_scope: None (مدیر کل) همه را می‌پذیرد؛ وگرنه شعبه باید یکی از شعب مجاز باشد."""
    return scope is None or any(same_branch(branch, b) for b in scope)


def officer_choose_branch(db: Session, p: Principal | None, requested=None):
    """
    برای عملیاتی که باید «روی یک شعبه» انجام شود (ساخت، آمار، مالی...): اگر مسئول شعبه‌ای خواسته و مجاز است همان،
    وگرنه شعبه‌ی فعال/خودش. برای مدیر کل None (او خودش هر شعبه‌ای را می‌دهد).
    """
    if staff_role(p) != ROLE_OFFICER:
        return None
    wanted = (requested or '').strip() if isinstance(requested, str) else ''
    if wanted:
        for name in officer_branches(db, p):
            if same_branch(name, wanted):
                return name
    return officer_branch_name(db, p)


# ---------------------------------------------------------------------------
# وابستگی‌های FastAPI (جایگزین کلاس‌های permission در DRF)
# ---------------------------------------------------------------------------
def require_staff(p: Principal | None = Depends(current_principal)) -> Principal:
    """فقط مدیر کل یا مسئول آموزش."""
    if p is None:
        raise HTTPException(403, NOT_AUTH)
    if staff_role(p) is None:
        raise HTTPException(403, FORBIDDEN)
    return p


def _officer_granted(request: Request, p: Principal | None) -> bool:
    """مسئولِ آموزش که مدیر کل این بخش را صریحاً به او داده است (sections.GRANT_RULES)."""
    from .sections import officer_granted
    return officer_granted(p, request.url.path, request.method)


def require_manager(request: Request, p: Principal | None = Depends(current_principal)) -> Principal:
    """فقط مدیر کل (یا مسئولی که مدیر کل همین بخش را به او داده)."""
    if p is None:
        raise HTTPException(403, NOT_AUTH)
    if staff_role(p) != ROLE_MANAGER and not _officer_granted(request, p):
        raise HTTPException(403, FORBIDDEN)
    return p


def _write_guard(request: Request, p: Principal | None, manager_only: bool):
    """خواندن برای همه؛ نوشتن فقط کارکنان آموزش (یا فقط مدیر کل)."""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return p
    if p is None:
        raise HTTPException(403, NOT_AUTH)
    role = staff_role(p)
    if role is None or (manager_only and role != ROLE_MANAGER and not _officer_granted(request, p)):
        raise HTTPException(403, FORBIDDEN)
    return p


def read_open_write_staff(request: Request, p: Principal | None = Depends(current_principal)):
    """مثل ReadOnlyOrEducationStaff: خواندن برای همه، نوشتن مدیر کل یا مسئول آموزش."""
    return _write_guard(request, p, False)


def read_open_write_manager(request: Request, p: Principal | None = Depends(current_principal)):
    """مثل ReadOnlyOrEducationManager: خواندن برای همه، نوشتن فقط مدیر کل."""
    return _write_guard(request, p, True)


def require_staff_or_teacher(p: Principal | None = Depends(current_principal)) -> Principal:
    """مدیر کل، مسئول آموزش یا مدرس."""
    if p is None:
        raise HTTPException(403, NOT_AUTH)
    if staff_role(p) is None and teacher_employee(p) is None:
        raise HTTPException(403, FORBIDDEN)
    return p
