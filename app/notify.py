# -*- coding: utf-8 -*-
"""
اعلان خودکار محرومیت (همان class_management/signals.py جنگو): هر بار برای دانش‌پژوهی محرومیت ثبت یا برداشته
شود، یک اعلان در بخش «اعلانات» پنل خودش ساخته می‌شود.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .ban_utils import jalali_str
from .models import Enrollment, Member, Notification


def ban_notice(db: Session, ban):
    """محرومیت جدید (یا تغییر مدت/دلیل یک محرومیت موجود): اعلان «محروم شدید» با مدت و دلیل."""
    if ban.ends_at:
        period = f'تا تاریخ {jalali_str(ban.ends_at)}'
    else:
        period = 'تا زمان رفع توسط مدیریت'
    text = f'شما از ثبت‌نام در کلاس‌ها محروم شدید. مدت محرومیت: {period}.'
    if ban.reason:
        text += f' دلیل: {ban.reason}'
    db.add(Notification(member_id=ban.member_id, kind='ban', title='محرومیت از ثبت‌نام', text=text))


def unban_notice(db: Session, member_id):
    """برداشته‌شدن محرومیت (دستی یا خودکار): اعلان «محرومیت شما برداشته شد»."""
    if db.get(Member, member_id) is None:
        return
    db.add(Notification(member_id=member_id, kind='unban', title='پایان محرومیت',
                        text='محرومیت شما برداشته شد و دوباره می‌توانید در کلاس‌ها ثبت‌نام کنید.'))


def class_not_held(db: Session, cls):
    """عدم تشکیل کلاس: برای هر دانش‌پژوه ثبت‌نام‌شده‌ی کلاس یک اعلان در پنل خودش ساخته می‌شود."""
    member_ids = set(db.scalars(select(Enrollment.member_id).where(Enrollment.class_obj_id == cls.id)))
    for mid in member_ids:
        db.add(Notification(member_id=mid, kind='class', class_name=cls.name, title='عدم تشکیل کلاس',
                            text=f'متأسفانه کلاس «{cls.name}» تشکیل نمی‌شود.'))
