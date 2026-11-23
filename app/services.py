# -*- coding: utf-8 -*-
"""منطق مشترک core: نام‌کاربری، ساخت حساب، تأیید متقاضی (همان core/services.py جنگو)."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Employee, Member, TeacherApplicant, User
from .security import make_password


class ApprovalError(Exception):
    """وقتی تأیید درخواست یا ساخت حساب ممکن نیست (مثلاً نام کاربری تکراری)."""


def create_user(db: Session, username, password, first_name='', last_name='') -> User:
    """مثل User.objects.create_user: حساب عادی (نه مدیر سیستم) با رمز هش‌شده."""
    user = User(username=username, password=make_password(password), first_name=first_name, last_name=last_name,
                email='', is_superuser=False, is_staff=False, is_active=True)
    db.add(user)
    db.flush()
    return user


def ensure_username_available(db: Session, username: str, exclude_user_pk=None) -> None:
    """
    مطمئن می‌شود نام کاربری قابل استفاده است، وگرنه ApprovalError:
      ۱) حساب مدیر سیستم (superuser/staff): رد
      ۲) حساب واقعی (نیروی انسانی یا دانش‌پژوه): رد
      ۳) حساب «یتیم» (نه Employee نه Member): حذف می‌شود و نام آزاد می‌شود.
    """
    q = select(User).where(User.username == username)
    if exclude_user_pk is not None:
        q = q.where(User.id != exclude_user_pk)
    user = db.scalars(q).first()
    if user is None:
        return
    if user.is_superuser or user.is_staff:
        raise ApprovalError(f'نام کاربری «{username}» متعلق به حساب مدیر سیستم است؛ نام کاربری دیگری وارد کنید.')
    has_employee = db.scalars(select(Employee.id).where(Employee.user_id == user.id)).first() is not None
    has_member = db.scalars(select(Member.id).where(Member.user_id == user.id)).first() is not None
    if has_employee or has_member:
        raise ApprovalError(f'نام کاربری «{username}» قبلاً استفاده شده؛ نام کاربری دیگری وارد کنید.')
    db.delete(user)
    db.flush()


def approve_teacher_applicant(db: Session, applicant: TeacherApplicant, username, password) -> Employee:
    """درخواست را تأیید می‌کند: حساب ورود + نیروی انسانی «مدرس» می‌سازد و وضعیت را «approved» می‌کند."""
    if applicant.status == 'approved':
        raise ApprovalError('این درخواست قبلاً تأیید شده است.')
    username = (username or '').strip()
    if not username:
        raise ApprovalError('برای تأیید، نام کاربری لازم است.')
    if not password:
        raise ApprovalError('برای تأیید، رمز عبور لازم است.')
    if len(password) < 6:
        raise ApprovalError('رمز عبور باید حداقل ۶ کاراکتر باشد.')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
        raise ApprovalError('نام کاربری فقط می‌تواند شامل حروف/رقم انگلیسی و . _ - باشد.')
    ensure_username_available(db, username)
    user = create_user(db, username, password, applicant.first_name, applicant.last_name)
    employee = Employee(
        user_id=user.id, name=f'{applicant.first_name} {applicant.last_name}'.strip(), role='مدرس',
        depts=applicant.depts or [], reqtype=applicant.reqtype or [], branch=applicant.branch,
        phone=applicant.phone, national_id=applicant.national_id, father_name=applicant.father_name,
        iban=applicant.iban, birth_date=applicant.birth_date, education_level=applicant.education_level,
        address=applicant.address, photo=applicant.photo or None, resume=applicant.resume or None,
    )
    db.add(employee)
    applicant.status = 'approved'
    db.flush()
    return employee
