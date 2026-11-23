# -*- coding: utf-8 -*-
"""
ابزارهای مشترک بخش «مدیریت کلاس‌ها» (class_management):
  - متن نمایشی کلیدهای خارجی در لاگ (همان str() مدل‌های جنگو)
  - تنظیمات سراسری سایت (تک‌رکورد) و وضعیت «ثبت‌نام عمومی باز است؟»
  - محدودکردن مسئول آموزش به شعبه‌ی خودش
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .common import default_fk_text
from .models import AcademicTerm, Department, Lesson, SiteSettings
from .permissions import ROLE_OFFICER, officer_branch_name, same_branch, staff_role
from .utils import today_jalali


def fk_text(obj, col, value):
    """متن کلید خارجی در «قبل و بعد» لاگ؛ مثل str(شیء) در جنگو."""
    from sqlalchemy.orm import object_session
    try:
        target = next(iter(col.foreign_keys)).column.table.name
        session = object_session(obj)
        if session is not None:
            if target == 'class_management_department':
                row = session.get(Department, value)
                return row.name if row else value
            if target == 'class_management_lesson':
                row = session.get(Lesson, value)
                if row:
                    dept = session.get(Department, row.department_id)
                    return f'{row.name} ({dept.name if dept else ""})'
                return value
    except Exception:
        pass
    return default_fk_text(obj, col, value)


def site_settings(db: Session) -> SiteSettings:
    """تنظیمات سایت (فقط یک رکورد با شناسه‌ی ۱؛ اگر نبود ساخته می‌شود)."""
    obj = db.get(SiteSettings, 1)
    if obj is None:
        obj = SiteSettings(id=1)
        db.add(obj)
        db.commit()
    return obj


def _today_in_registration_window(db: Session):
    jy, jm, jd = today_jalali()
    today_value = jy * 10000 + jm * 100 + jd
    for term in db.scalars(select(AcademicTerm).where(AcademicTerm.year == jy, AcademicTerm.is_active.is_(True))):
        reg = term.registration
        start = term.year * 10000 + reg['start']['m'] * 100 + reg['start']['d']
        end = term.year * 10000 + reg['end']['m'] * 100 + reg['end']['d']
        if start <= today_value <= end:
            return True
    return False


def public_registration_enabled(db: Session, settings: SiteSettings | None = None):
    """سه حالت: باز-دستی، بسته-دستی، خودکار (بر اساس بازه‌ی «ثبت‌نام» دوره‌های تقویم)."""
    settings = settings or site_settings(db)
    if settings.registration_mode == 'open':
        return True
    if settings.registration_mode == 'closed':
        return False
    return _today_in_registration_window(db)


def scope_rows_to_officer(db: Session, p, rows, get_branch):
    """اگر کاربر «مسئول آموزش» است فقط ردیف‌های شعبه‌ی خودش را نگه می‌دارد (مدیر: همه)."""
    own = officer_branch_name(db, p)
    if own is None:
        return list(rows)
    if not own:
        return []
    return [r for r in rows if same_branch(get_branch(r), own)]


def branch_key(db: Session, name):
    """نام شعبه برای مقایسه: نام استانداردِ جدول شعب، وگرنه خود متن."""
    from .permissions import canonical_branch_name
    return canonical_branch_name(db, name) or (name or '').strip()
