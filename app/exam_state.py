# -*- coding: utf-8 -*-
"""
منطق مشترک آزمون‌ها (همان بخشی از class_management/placement.py جنگو که پنل دانش‌پژوه و آزمون کلاسی لازم دارند):
سؤال‌های قابل‌استفاده‌ی یک درس، بازه‌ی آزمونِ یک کلاس از تقویم آموزشی و وضعیت آزمونِ یک ثبت‌نام.
"""
import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .common import TEHRAN
from .models import AcademicTerm, Class, Enrollment, Lesson, PlacementAttempt, Question
from .utils import gregorian_to_jalali

QUESTION_COUNT = 25          # تعداد سؤال هر آزمون


def valid_options(q: Question):
    """گزینه‌های سالم یک سؤال: ۲ تا ۴ گزینه‌ی متنی که دقیقاً یکی درست است."""
    opts = q.options if isinstance(q.options, list) else []
    if not (2 <= len(opts) <= 4):
        return None
    if any(not isinstance(o, dict) or not str(o.get('text', '')).strip() for o in opts):
        return None
    if sum(1 for o in opts if o.get('is_correct')) != 1:
        return None
    return opts


def usable_questions(db: Session, lesson: Lesson):
    """سؤال‌های قابل‌استفاده‌ی بانکِ یک درس (فقط سؤال‌های سالمِ فعال؛ سؤال غیرفعال در آزمون نمی‌آید)."""
    return [q for q in db.scalars(select(Question).where(Question.lesson_id == lesson.id, Question.is_active.is_(True)))
            if valid_options(q) is not None]


def jalali_today_value():
    d = datetime.datetime.now(TEHRAN).date()
    y, m, dd = gregorian_to_jalali(d.year, d.month, d.day)
    return y * 10000 + m * 100 + dd


def _fmt(year, point):
    return f"{year}/{int(point['m']):02d}/{int(point['d']):02d}"


def exam_window(db: Session, cls: Class | None):
    """
    بازه‌ی آزمونِ یک کلاس از تقویم آموزشی: (وضعیت, تاریخ شروع, تاریخ پایان)
    وضعیت: not_yet / open / closed / no_term
    """
    term = db.get(AcademicTerm, cls.term_id) if cls is not None and cls.term_id else None
    if term is None or not isinstance(term.exam, dict):
        return 'no_term', None, None
    ex, y = term.exam, term.year
    start_v = y * 10000 + int(ex['start']['m']) * 100 + int(ex['start']['d'])
    end_v = y * 10000 + int(ex['end']['m']) * 100 + int(ex['end']['d'])
    today = jalali_today_value()
    state = 'not_yet' if today < start_v else ('closed' if today > end_v else 'open')
    return state, _fmt(y, ex['start']), _fmt(y, ex['end'])


def class_exam_state(db: Session, enr: Enrollment):
    """وضعیت آزمون یک ثبت‌نام برای نمایش/شروع: (state, start, end, attempt)"""
    attempt = db.scalars(select(PlacementAttempt).where(PlacementAttempt.enrollment_id == enr.id,
                                                        PlacementAttempt.kind == 'class')).first()
    cls = db.get(Class, enr.class_obj_id) if enr.class_obj_id else None
    win, start, end = exam_window(db, cls)
    if attempt is not None:
        st = 'in_progress' if attempt.status == 'in_progress' else (
            'cancelled' if attempt.status == 'cancelled' else 'taken')
        return st, start, end, attempt
    if enr.absent:
        return 'absent', start, end, None
    if win != 'open':
        return win, start, end, None
    lesson_id = (cls.lesson_id if cls else None) or enr.lesson_id
    lesson = db.get(Lesson, lesson_id) if lesson_id else None
    if lesson is None or len(usable_questions(db, lesson)) < QUESTION_COUNT:
        return 'no_questions', start, end, None
    return win, start, end, None
