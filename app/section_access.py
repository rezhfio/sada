# -*- coding: utf-8 -*-
"""
«دسترسی به بخش‌ها»: مدیر کل برای هر (شعبه، دوره) بخش‌های امور مالی، حضور و غیاب، گواهینامه، آزمون و نظرسنجی را
خاموش می‌کند، و گزینه‌ی «مشاهده‌ی کلاس‌های ترم قبل» را (که پیش‌فرض خاموش است) روشن می‌کند.
نبودن رکورد برای یک (دوره، شعبه) یعنی پیش‌فرض‌ها.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import SectionAccess
from .permissions import same_branch

# (کلید، برچسب، پیش‌فرض)
SECTIONS = [
    ('finance', 'دسترسی به امور مالی', True),
    ('attendance', 'دسترسی به حضور و غیاب', True),
    ('certificate', 'دسترسی به گواهینامه و صدور گواهینامه', True),
    ('exam', 'دسترسی به آزمون', True),
    ('survey', 'دسترسی به نظرسنجی', True),
    ('general_survey', 'دسترسی به نظرسنجی‌های عمومی', True),
    ('placement_exam', 'دسترسی به آزمون تعیین سطح', True),
    ('free_exam', 'دسترسی به آزمون آزاد', True),
    ('prev_classes', 'دسترسی به مشاهده‌ی کلاس‌های ترم قبل دانش‌پژوهان', False),
]
KEYS = [k for k, _, _ in SECTIONS]
DEFAULTS = {k: d for k, _, d in SECTIONS}

MESSAGES = {
    'finance': 'دسترسی به امور مالی برای این شعبه در این دوره غیرفعال است.',
    'attendance': 'دسترسی به حضور و غیاب برای این شعبه در این دوره غیرفعال است.',
    'certificate': 'صدور گواهینامه برای این شعبه در این دوره غیرفعال است.',
    'exam': 'برگزاری آزمون برای این شعبه در این دوره غیرفعال است.',
    'survey': 'نظرسنجی برای این شعبه در این دوره غیرفعال است.',
    'general_survey': 'نظرسنجی‌های عمومی برای این شعبه در این دوره غیرفعال است.',
    'placement_exam': 'آزمون تعیین سطح برای این شعبه در این دوره غیرفعال است.',
    'free_exam': 'آزمون آزاد برای این شعبه در این دوره غیرفعال است.',
}


def flags(db: Session, term_id, branch):
    """وضعیت همه‌ی بخش‌ها برای (دوره، شعبه) به‌شکل {کلید: bool}."""
    out = dict(DEFAULTS)
    if term_id is None or not branch:
        return out
    for row in db.scalars(select(SectionAccess).where(SectionAccess.term_id == term_id)):
        if same_branch(row.branch, branch):
            for k in KEYS:
                out[k] = bool(getattr(row, k))
            break
    return out


def allowed(db: Session, key, term_id, branch):
    """آیا بخش `key` برای (دوره، شعبه) فعال است؟"""
    return flags(db, term_id, branch)[key]


def allowed_for_class(db: Session, key, cls):
    """همان allowed، با دوره و شعبه‌ی خودِ کلاس."""
    return allowed(db, key, getattr(cls, 'term_id', None), getattr(cls, 'branch', ''))


def allowed_now(db: Session, key, branch):
    """برای بخش‌هایی که به کلاس وصل نیستند (آزمون تعیین سطح/آزاد، نظرسنجی عمومی): دوره‌ی جاری و شعبه‌ی داده‌شده."""
    from . import term_access
    term = term_access.current_term(term_access.all_terms(db))
    return allowed(db, key, term.id if term else None, branch)
