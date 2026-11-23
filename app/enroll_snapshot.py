# -*- coding: utf-8 -*-
"""
نسخه‌ی ثابت (snapshot) اطلاعات کلاس روی ثبت‌نام، و محاسبه‌ی «مدت دوره».
با حذف کلاس/درس/شعبه، «سوابق آموزشی» دانش‌پژوه بی‌نام نمی‌شود.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AcademicTerm, Class, Department, Enrollment, Lesson


def duration_hours_raw(cls: Class):
    """
    مدت کل دوره (ساعت): هر دوره یک ماه (۴ هفته)؛ تعداد روزهای هفته × ساعت هر جلسه × ۴.
    اگر روز یا ساعت‌ها ناقص/نامعتبر باشد None.
    """
    if not cls.day or not cls.start_time or not cls.entry_time:
        return None
    days_count = len([d for d in cls.day.split('،') if d.strip()])
    if days_count == 0:
        return None
    try:
        sh, sm = (int(x) for x in cls.start_time.split(':'))
        eh, em = (int(x) for x in cls.entry_time.split(':'))
    except (ValueError, AttributeError):
        return None
    session_hours = (eh * 60 + em - (sh * 60 + sm)) / 60
    if session_hours <= 0:
        return None
    return days_count * 4 * session_hours


def fill_snapshot(db: Session, enr: Enrollment, cls: Class | None = None):
    """اطلاعات کلاسِ فعلی را روی خودِ ثبت‌نام کپی می‌کند (بدون commit)."""
    cls = cls or (db.get(Class, enr.class_obj_id) if enr.class_obj_id else None)
    if cls is None:
        return
    lesson_id = cls.lesson_id or enr.lesson_id
    lesson = db.get(Lesson, lesson_id) if lesson_id else None
    dept = db.get(Department, cls.department_id) if cls.department_id else None
    term = db.get(AcademicTerm, cls.term_id) if cls.term_id else None
    enr.class_name = cls.name or ''
    enr.lesson_name = lesson.name if lesson else ''
    enr.department_name = dept.name if dept else ''
    enr.branch = cls.branch or ''
    enr.class_type = cls.class_type or ''
    enr.term_year = term.year if term else None
    enr.term_order = term.order if term else None
    try:
        enr.duration_hours = duration_hours_raw(cls)
    except Exception:
        enr.duration_hours = None


def keep_before_class_delete(db: Session, class_ids):
    """درست قبل از حذف کلاس‌ها، اطلاعات همان لحظه‌ی هر کلاس روی ثبت‌نام‌هایش ذخیره می‌شود (pre_delete جنگو)."""
    ids = list(class_ids)
    if not ids:
        return
    for enr in db.scalars(select(Enrollment).where(Enrollment.class_obj_id.in_(ids))):
        fill_snapshot(db, enr)
