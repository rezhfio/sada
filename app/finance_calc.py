# -*- coding: utf-8 -*-
"""
محاسبات امور مالی (حق‌التدریس مدرسین) - مشترک بین صفحه‌ی مالی و آنالیتیکس.
ساعت خودکار هر کلاس همیشه تازه از حضور و غیاب خوانده می‌شود.
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .iban import bank_of
from .models import AttendanceMark, Branch, Class, Department, Employee, Enrollment, FeeSheet, Lesson
from .permissions import same_branch


def canonical_branch(db: Session, name):
    """نام استانداردِ شعبه (مطابق جدول شعب) یا None."""
    for b in db.scalars(select(Branch.name)):
        if same_branch(b, name):
            return b
    return None


def session_hours(cls: Class):
    """ساعت هر جلسه‌ی کلاس (فاصله‌ی ساعت شروع تا پایان)؛ None اگر زمان‌بندی کامل نباشد."""
    try:
        sh, sm = (int(x) for x in cls.start_time.split(':'))
        eh, em = (int(x) for x in cls.entry_time.split(':'))
    except (ValueError, AttributeError):
        return None
    h = (eh * 60 + em - (sh * 60 + sm)) / 60
    return h if h > 0 else None


def auto_hours(db: Session, cls: Class):
    """
    ساعت تدریسِ خودکار: جلسه‌هایی که برای دست‌کم یک دانش‌پژوه حضور ثبت شده (کنسل‌شده‌ها حساب نمی‌شوند،
    جبرانی‌ها حساب می‌شوند) × ساعت هر جلسه.
    """
    from .routers.classmgmt_student import session_columns      # import تنبل: وابستگی دوری پیش نیاید
    from . import section_access
    # حضور و غیاب این شعبه/دوره غیرفعال است ← ساعت خودکار وجود ندارد و باید دستی وارد شود
    if not section_access.allowed_for_class(db, 'attendance', cls):
        return 0, session_hours(cls), 0.0
    valid = {c['id'] for c in session_columns(db, cls)}
    marked = set(db.scalars(
        select(AttendanceMark.session).join(Enrollment, Enrollment.id == AttendanceMark.enrollment_id)
        .where(Enrollment.class_obj_id == cls.id, AttendanceMark.session.in_(valid)).distinct())) if valid else set()
    sh = session_hours(cls)
    held = len(marked)
    return held, sh, (round(held * sh, 2) if sh else 0.0)


def build(db: Session, branch, term, sheet):
    """مدرسین و کلاس‌های شعبه در دوره، با ساعت خودکار و دستی."""
    overrides = (sheet.overrides if sheet else {}) or {}
    notes = (sheet.notes if sheet else {}) or {}
    classes = sorted((c for c in db.scalars(select(Class).where(Class.term_id == term.id))
                      if same_branch(c.branch, branch) and c.teacher_id), key=lambda c: (c.name, c.id))
    teachers = {}
    for c in classes:
        held, sh, auto = auto_hours(db, c)
        manual = overrides.get(str(c.id))
        lesson = db.get(Lesson, c.lesson_id) if c.lesson_id else None
        dept = db.get(Department, c.department_id) if c.department_id else None
        row = {
            'id': c.id, 'name': c.name, 'lesson': lesson.name if lesson else '',
            'department': dept.name if dept else '',
            'sessions_held': held, 'session_hours': sh, 'auto_hours': auto,
            'manual_hours': manual, 'hours': float(manual) if manual is not None else auto,
            'no_attendance': held == 0,
            'type': c.class_type,
            'students': len(list(db.scalars(select(Enrollment.id).where(Enrollment.class_obj_id == c.id)))),
        }
        if c.teacher_id not in teachers:
            emp = db.get(Employee, c.teacher_id)
            teachers[c.teacher_id] = {'id': c.teacher_id, 'name': emp.name, 'classes': [],
                                      'note': notes.get(str(c.teacher_id), ''), 'iban': emp.iban or '',
                                      'iban_bank': bank_of(emp.iban), 'phone': emp.phone or ''}
        teachers[c.teacher_id]['classes'].append(row)
    out = list(teachers.values())
    for t in out:
        t['hours'] = round(sum(r['hours'] for r in t['classes']), 2)
        t['hours_inperson'] = round(sum(r['hours'] for r in t['classes'] if r['type'] == 'حضوری'), 2)
        t['hours_virtual'] = round(sum(r['hours'] for r in t['classes'] if r['type'] == 'مجازی'), 2)
    out.sort(key=lambda t: t['name'])
    return out


def per_capita_summary(db: Session, term, branches=None):
    """
    «سرانه‌ی آموزشی» دوره = مجموع حق‌التدریس ÷ مجموع دانش‌پژوهان کلاس‌های مدرسین.
    فقط شعبه‌هایی حساب می‌شوند که برگه‌ی حق‌التدریس برایشان ذخیره شده؛ branches=None یعنی ملی؛ بدون برگه None.
    """
    sheets = [sh for sh in db.scalars(select(FeeSheet).where(FeeSheet.term_id == term.id, FeeSheet.rate > 0))
              if branches is None or any(same_branch(sh.branch, b) for b in branches)]
    if not sheets:
        return None
    tot = {'amount': 0, 'students': 0, 'hours': 0.0}
    by_type = {'حضوری': {'amount': 0, 'students': 0, 'hours': 0.0}, 'مجازی': {'amount': 0, 'students': 0, 'hours': 0.0}}
    for sh in sheets:
        for t in build(db, sh.branch, term, sh):
            for c in t['classes']:
                amount = int(round(Decimal(str(c['hours'])) * sh.rate))
                for bucket in (tot, by_type.get(c['type'], {})):
                    if bucket:
                        bucket['amount'] += amount
                        bucket['students'] += c['students']
                        bucket['hours'] += c['hours']
    fin = lambda b: {**b, 'hours': round(b['hours'], 2),
                     'per_capita': int(round(b['amount'] / b['students'])) if b['students'] else None}
    return {'sheets': len(sheets), **fin(tot), 'by_type': {k: fin(v) for k, v in by_type.items()}}
