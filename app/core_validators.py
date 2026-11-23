# -*- coding: utf-8 -*-
"""
اعتبارسنجیِ مشترکِ فیلدهای مدرس/متقاضی/متصدی (همان قواعد core/serializers.py در جنگو).
خطاها FieldError هستند و پیام‌شان همان پیام فارسیِ قبلی است.
"""
import re

from .common import FieldError
from .iban import is_valid_iban, normalize_iban
from .utils import parse_jalali_date, to_english_digits

EDUCATION_LEVELS = ['سیکل', 'دیپلم', 'کاردانی', 'کارشناسی', 'کارشناسی ارشد', 'دکتری']
TEACHING_TYPES = ['حضوری', 'مجازی']
MAX_PHOTO_SIZE = 100 * 1024
MAX_RESUME_SIZE = 5 * 1024 * 1024

IRAN_PROVINCES = [
    'آذربایجان شرقی', 'آذربایجان غربی', 'اردبیل', 'اصفهان', 'البرز', 'ایلام', 'بوشهر', 'تهران',
    'چهارمحال و بختیاری', 'خراسان جنوبی', 'خراسان رضوی', 'خراسان شمالی', 'خوزستان', 'زنجان', 'سمنان',
    'سیستان و بلوچستان', 'فارس', 'قزوین', 'قم', 'کردستان', 'کرمان', 'کرمانشاه', 'کهگیلویه و بویراحمد',
    'گلستان', 'گیلان', 'لرستان', 'مازندران', 'مرکزی', 'هرمزگان', 'همدان', 'یزد',
]


def clean_mobile(value):
    cleaned = to_english_digits(value).strip().replace(' ', '')
    if not re.fullmatch(r'09\d{9}', cleaned):
        raise FieldError('شماره تماس باید یک شماره موبایل ۱۱ رقمی باشد (مثل ۰۹۱۲۳۴۵۶۷۸۹).')
    return cleaned


def clean_national_id(value, allow_blank=False):
    cleaned = to_english_digits(value).strip()
    if not cleaned and allow_blank:
        return ''
    if not re.fullmatch(r'\d{10}', cleaned):
        raise FieldError('کد ملی باید دقیقاً ۱۰ رقم باشد.')
    return cleaned


def clean_iban(value, allow_blank=True):
    iban = normalize_iban(value)
    if not iban:
        if allow_blank:
            return ''
        raise FieldError('شماره شبا را وارد کنید.')
    if not is_valid_iban(iban):
        raise FieldError('شماره شبا نامعتبر است؛ باید IR و ۲۴ رقم صحیح (مثلاً IR120120000000001234567890) باشد.')
    return iban


def clean_birth_date(value):
    text = (value or '').strip()
    if text and parse_jalali_date(text) is None:
        raise FieldError('تاریخ تولد نامعتبر است؛ یک تاریخ شمسیِ واقعی و نه در آینده وارد کنید (مثل ۱۳۷۰/۰۵/۱۲).')
    return text


def clean_education(value):
    text = (value or '').strip()
    if text and text not in EDUCATION_LEVELS:
        raise FieldError('میزان تحصیلات باید یکی از گزینه‌های فهرست باشد.')
    return text


def clean_string_list(value, label, allowed=None):
    if not isinstance(value, list):
        raise FieldError(f'{label} باید یک فهرست باشد.')
    items = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise FieldError(f'{label} فقط می‌تواند شامل نام‌های معتبر باشد.')
        item = item.strip()
        if allowed is not None and item not in allowed:
            raise FieldError(f'«{item}» در {label} مجاز نیست.')
        if item not in items:
            items.append(item)
    return items


def check_photo_file(upload):
    if upload is None:
        return upload
    if upload.size > MAX_PHOTO_SIZE:
        raise FieldError('حجم عکس نباید بیشتر از ۱۰۰ کیلوبایت باشد.')
    name = (upload.name or '').lower()
    head = upload.head()
    is_jpeg = head.startswith(b'\xff\xd8\xff') and name.endswith(('.jpg', '.jpeg'))
    is_png = head.startswith(b'\x89PNG\r\n\x1a\n') and name.endswith('.png')
    is_webp = head[:4] == b'RIFF' and head[8:12] == b'WEBP' and name.endswith('.webp')
    if not (is_jpeg or is_png or is_webp):
        raise FieldError('عکس باید یک فایل واقعیِ JPG، PNG یا WebP باشد.')
    return upload


def check_resume_file(upload):
    if upload is None:
        return upload
    if upload.size > MAX_RESUME_SIZE:
        raise FieldError('حجم رزومه نباید بیشتر از ۵ مگابایت باشد.')
    name = (upload.name or '').lower()
    head = upload.head()
    is_pdf = head.startswith(b'%PDF') and name.endswith('.pdf')
    is_docx = head.startswith(b'PK\x03\x04') and name.endswith('.docx')
    is_doc = head.startswith(b'\xd0\xcf\x11\xe0') and name.endswith('.doc')
    if not (is_pdf or is_docx or is_doc):
        raise FieldError('رزومه باید یک فایل واقعیِ PDF یا Word (doc/docx) باشد.')
    return upload
