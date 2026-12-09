# -*- coding: utf-8 -*-
"""
هویت کاربر جاری.

Principal = کاربر + پروفایل دانش‌پژوه (member) + پروفایل نیروی انسانی (employee).
نشست در کوکی امضاشده‌ی «sessionid» نگه داشته می‌شود (stateless).
"""
import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Employee, Member, User
from .security import read_session

SESSION_COOKIE = 'sessionid'
CSRF_COOKIE = 'csrftoken'


class Principal:
    """کاربر واردشده همراه با پروفایل‌هایش."""

    def __init__(self, user: User, member: Member | None, employee: Employee | None):
        self.user = user
        self.member = member
        self.employee = employee

    is_authenticated = True

    @property
    def id(self):
        return self.user.id


def load_principal(db: Session, user_id: int) -> Principal | None:
    """بارگذاری کاربر فعال و پروفایل‌هایش از دیتابیس (یا None)."""
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    member = db.scalars(select(Member).where(Member.user_id == user.id)).first()
    employee = db.scalars(select(Employee).where(Employee.user_id == user.id)).first()
    if employee is not None and branch_is_inactive_for(db, employee):
        return None          # شعبه غیرفعال: مدیران (مسئول آموزش) آن شعبه نمی‌توانند وارد شوند
    return Principal(user, member, employee)


def branch_is_inactive_for(db: Session, employee) -> bool:
    """مسئول آموزشِ یک شعبه‌ی غیرفعال؟ (دانش‌پژوهان و بقیه تأثیری نمی‌گیرند)"""
    from .models import Branch
    from .permissions import ROLE_OFFICER, same_branch
    if employee.role != ROLE_OFFICER or not (employee.branch or '').strip():
        return False
    return any(same_branch(b.name, employee.branch) for b in db.scalars(select(Branch).where(Branch.is_active.is_(False))))


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal | None:
    """کاربر جاری از روی کوکی نشست؛ اگر وارد نشده باشد None. (در هر درخواست یک‌بار محاسبه می‌شود.)"""
    cached = getattr(request.state, 'principal', '__unset__')
    if cached != '__unset__':
        return cached
    token = request.cookies.get(SESSION_COOKIE)
    uid = read_session(token) if token else None
    principal = load_principal(db, uid) if uid else None
    request.state.principal = principal
    return principal


def require_login(principal: Principal | None = Depends(current_principal)) -> Principal:
    """مسیر فقط برای کاربر واردشده (همان پاسخ DRF)."""
    if principal is None:
        raise HTTPException(403, 'اطلاعات برای اعتبارسنجی ارسال نشده است.')
    return principal


def new_csrf() -> str:
    return secrets.token_urlsafe(32)
