# -*- coding: utf-8 -*-
"""کامل‌بودن اطلاعات یک عضو (همان members/profile.py جنگو)؛ هم برای نشان «اطلاعات ناقص» هم ثبت‌نام."""
from .utils import parse_jalali_date

INCOMPLETE_INFO_MESSAGE = 'اطلاعات شما ناقص است؛ لطفاً برای رفع این مشکل با شعبه‌ی مربوطه تماس حاصل فرمایید.'


def member_missing_fields(member, user):
    """فهرست اطلاعات ناقص عضو (به فارسی)؛ لیست خالی یعنی اطلاعات کامل است."""
    required = [
        ('نام', user.first_name),
        ('نام خانوادگی', user.last_name),
        ('نام پدر', member.father_name),
        ('تاریخ تولد', member.birth_date),
        ('کد ملی', member.national_id),
        ('کد عضویت', member.membership_code),
        ('شماره موبایل', member.phone),
        ('استان', member.province),
        ('شعبه', member.branch),
    ]
    missing = [label for label, value in required if not (value or '').strip()]
    if member.birth_date and member.birth_date.strip() and parse_jalali_date(member.birth_date) is None:
        missing.append('تاریخ تولد (نامعتبر)')
    return missing
