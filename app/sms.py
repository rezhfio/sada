# -*- coding: utf-8 -*-
"""
لایه‌ی ارسال پیامک.

فعلاً به سرویس واقعی (کاوه‌نگار/ملی‌پیامک/...) وصل نیست و فقط در لاگ سرور چاپ می‌شود.
وقتی کلید API آماده شد، فقط بدنه‌ی همین یک تابع عوض می‌شود.
"""
import logging

logger = logging.getLogger('sms')


def send_sms(phone: str, message: str) -> bool:
    """ارسال پیامک (Placeholder): فقط چاپ می‌کند و همیشه True برمی‌گرداند."""
    logger.warning('[SMS PLACEHOLDER] به %s: %s', phone, message)
    print(f'[SMS PLACEHOLDER] به {phone}: {message}')
    return True
