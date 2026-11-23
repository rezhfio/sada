# -*- coding: utf-8 -*-
"""
بخش‌های قابل «باز/بسته‌شدن» برای «مسئول آموزش».

«مدیر کل» همیشه به همه‌چیز دسترسی دارد و می‌تواند دسترسی هر مسئول را به هر بخش ببندد؛ بخش‌های بسته در
Employee.denied_sections ذخیره می‌شود. قفل در یک جا (میدلور main.py) و بر اساس آدرس API اجرا می‌شود.
"""
import re

from .auth import Principal
from .permissions import ROLE_MANAGER, ROLE_OFFICER, staff_role

SECTIONS = [
    ('classes', 'کلاس‌ها، سمینارها، دروس و ثبت‌نام/نمرات'),
    ('questions', 'بانک سؤال'),
    ('teachers', 'مدرسین و درخواست‌های همکاری'),
    ('members', 'اعضا (دانش‌پژوهان)'),
    ('feedback', 'انتقادات و پیشنهادات'),
    ('survey', 'نظرسنجی کلاس‌ها'),
    ('finance', 'امور مالی'),
    ('logs', 'لاگ سامانه'),
]
SECTION_KEYS = [key for key, _ in SECTIONS]
SECTION_LABELS = dict(SECTIONS)

_WRITE = frozenset({'POST', 'PUT', 'PATCH', 'DELETE'})

# (الگوی آدرس، روش‌ها [None = همه]، کلید بخش) - اولین تطابق برنده است
RULES = [
    (re.compile(r'^/api/finance/'), None, 'finance'),
    (re.compile(r'^/api/logs/'), None, 'logs'),
    (re.compile(r'^/api/core/employees/'), None, 'teachers'),
    (re.compile(r'^/api/core/teacher-applicants/'), None, 'teachers'),
    (re.compile(r'^/api/classmgmt/teacher-permissions/'), None, 'teachers'),
    (re.compile(r'^/api/members/(\d+/.*)?$'), None, 'members'),
    (re.compile(r'^/api/classmgmt/questions/'), None, 'questions'),
    (re.compile(r'^/api/classmgmt/enrollments/'), None, 'classes'),
    (re.compile(r'^/api/classmgmt/(classes|seminars)/\d+/students/'), None, 'classes'),
    (re.compile(r'^/api/classmgmt/(classes|seminars|lessons)/'), _WRITE, 'classes'),
    (re.compile(r'^/api/feedback/class-survey/'), None, 'survey'),
    (re.compile(r'^/api/feedback/'), None, 'feedback'),
]


def section_for_request(path, method):
    """کلید بخشی که این درخواست به آن تعلق دارد، یا None."""
    for pattern, methods, section in RULES:
        if pattern.match(path) and (methods is None or method in methods):
            return section
    return None


def denied_sections(p: Principal | None):
    """بخش‌های بسته‌شده برای این «مسئول آموزش» (برای بقیه لیست خالی)."""
    if staff_role(p) != ROLE_OFFICER:
        return []
    return [k for k in (p.employee.denied_sections or []) if k in SECTION_LABELS]


def allowed_sections(p: Principal | None):
    """بخش‌هایی که این کاربرِ مدیریتی می‌تواند ببیند."""
    role = staff_role(p)
    if role == ROLE_MANAGER:
        return list(SECTION_KEYS)
    if role == ROLE_OFFICER:
        closed = set(denied_sections(p))
        return [k for k in SECTION_KEYS if k not in closed]
    return []
