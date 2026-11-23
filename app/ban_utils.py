# -*- coding: utf-8 -*-
"""
ابزار «بازه‌ی زمانی محرومیت» (همان members/ban_utils.py جنگو):
  * تبدیل ورودی (تعداد روز یا تاریخ پایانِ شمسی) به تاریخ پایان
  * نمایش تاریخ به شمسی
  * رفع خودکار محرومیت‌های سپری‌شده (purge_expired_bans)
"""
import datetime

from sqlalchemy import delete, select

from .common import TEHRAN
from .db import SessionLocal
from .models import MemberBan
from .utils import gregorian_to_jalali, jalali_to_gregorian, parse_jalali_date

# مدت پیش‌فرض محرومیتِ خودکار (غایب‌شدن در کلاس) به روز
DEFAULT_AUTO_BAN_DAYS = 90
MAX_BAN_DAYS = 3650


def auto_ban_days():
    return DEFAULT_AUTO_BAN_DAYS


def today():
    """تاریخ امروز به وقت تهران (مثل timezone.localdate در جنگو)."""
    return datetime.datetime.now(TEHRAN).date()


def jalali_str(d):
    """date -> '1405/08/04' ؛ خالی اگر None."""
    if not d:
        return ''
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f'{jy:04d}/{jm:02d}/{jd:02d}'


def jalali_to_date(text):
    """متن شمسی -> date میلادی (None اگر نامعتبر)."""
    parsed = parse_jalali_date(text, allow_future=True)
    if not parsed:
        return None
    gy, gm, gd = jalali_to_gregorian(*parsed)
    return datetime.date(gy, gm, gd)


def ends_at_from_data(data):
    """
    از بدنه‌ی درخواست: days (عدد؛ ۰ یا خالی = تا رفع دستی) یا ends_at (تاریخ شمسی).
    خروجی: date یا None (نامحدود). در ورودی نامعتبر ValueError با پیام فارسی.
    """
    raw_end = str(data.get('ends_at') or '').strip()
    if raw_end:
        d = jalali_to_date(raw_end)
        if d is None:
            raise ValueError('تاریخ پایان محرومیت معتبر نیست (نمونه: 1405/09/15).')
        if d < today():
            raise ValueError('تاریخ پایان محرومیت نمی‌تواند در گذشته باشد.')
        return d
    raw_days = str(data.get('days') or '').strip()
    if raw_days in ('', '0'):
        return None
    try:
        days = int(raw_days)
    except ValueError:
        raise ValueError('مدت محرومیت باید عدد (روز) باشد.')
    if days < 0 or days > MAX_BAN_DAYS:
        raise ValueError('مدت محرومیت معتبر نیست.')
    return today() + datetime.timedelta(days=days)


def purge_expired_bans():
    """محرومیت‌هایی که تاریخ پایانشان گذشته را خودکار برمی‌دارد؛ تعداد حذف‌شده را برمی‌گرداند."""
    from .notify import unban_notice
    with SessionLocal() as db:
        expired = list(db.scalars(select(MemberBan).where(MemberBan.ends_at.is_not(None), MemberBan.ends_at < today())))
        for ban in expired:
            db.delete(ban)
            unban_notice(db, ban.member_id)     # اعلان «محرومیت شما برداشته شد»
        db.commit()
        return len(expired)
