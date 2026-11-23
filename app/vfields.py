# -*- coding: utf-8 -*-
"""
فیلدهای اعتبارسنجی مشترک (مثل فیلدهای DRF) که روی Validator کار می‌کنند:
انتخابی (choice)، بولی، عدد صحیح و کلید خارجی (pk).
پیام‌های خطا دقیقاً همان پیام‌های فارسی DRF هستند.
"""
from sqlalchemy.orm import Session

from .common import MSG_NULL, MSG_REQUIRED, Validator, _MISSING

MAX_INT = 2147483647

_TRUE = {'true', 'True', 'TRUE', 't', 'T', 'y', 'Y', 'yes', 'YES', 'on', 'ON', '1', 1, True}
_FALSE = {'false', 'False', 'FALSE', 'f', 'F', 'n', 'N', 'no', 'NO', 'off', 'OFF', '0', 0, 0.0, False}


def _type_name(value):
    """نام نوع مقدار، همان‌طور که DRF در پیام خطا می‌نویسد (str، list، dict، ...)."""
    return type(value).__name__


def choice(v: Validator, name, choices, *, required=False, default=_MISSING, allow_null=False):
    """فیلد انتخابی: مقدار باید یکی از choices باشد."""
    raw = v._raw(name)
    if raw is _MISSING:
        if required and not v.partial:
            v._error(name, MSG_REQUIRED)
        elif default is not _MISSING and not v.partial:
            v.out[name] = default
        return
    if raw is None:
        if allow_null:
            v.out[name] = None
        else:
            v._error(name, MSG_NULL)
        return
    if isinstance(raw, (list, dict)) or str(raw) not in choices:
        v._error(name, f'"{raw}" یک انتخاب معتبر نیست.')
        return
    v.out[name] = str(raw)


def boolean(v: Validator, name, *, required=False, default=_MISSING):
    """فیلد بولی (true/false، ۰/۱، yes/no، ...)."""
    raw = v._raw(name)
    if raw is _MISSING:
        if v.body.is_form and not v.partial:
            v.out[name] = False         # DRF: در فرمِ HTML، چک‌باکسِ نیامده یعنی False
        elif required and not v.partial:
            v._error(name, MSG_REQUIRED)
        elif default is not _MISSING and not v.partial:
            v.out[name] = default
        return
    if raw is None:
        v._error(name, MSG_NULL)
        return
    try:
        if raw in _TRUE:
            v.out[name] = True
            return
        if raw in _FALSE:
            v.out[name] = False
            return
    except TypeError:       # list/dict (غیرقابل هش)
        pass
    v._error(name, 'باید یک مقدار منطقی(بولی) معتبر باشد.')


def integer(v: Validator, name, *, minimum=None, maximum=MAX_INT, required=False, allow_null=False,
            default=_MISSING):
    """عدد صحیح (عدد یا رشته‌ی عددی)."""
    raw = v._raw(name)
    if raw is _MISSING:
        if required and not v.partial:
            v._error(name, MSG_REQUIRED)
        elif default is not _MISSING and not v.partial:
            v.out[name] = default
        return
    if raw is None:
        if allow_null:
            v.out[name] = None
        else:
            v._error(name, MSG_NULL)
        return
    value = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and raw == int(raw):
        value = int(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if text.lstrip('+-').isdigit() and len(text) < 40:
            value = int(text)
    if value is None:
        v._error(name, 'یک مقدار عددی معتبر لازم است.')
        return
    if minimum is not None and value < minimum:
        v._error(name, f'این مقدار باید بزرگتر یا مساوی با {minimum} باشد.')
        return
    if maximum is not None and value > maximum:
        v._error(name, f'این مقدار باید کوچکتر یا مساوی با {maximum} باشد.')
        return
    v.out[name] = value


def pk(v: Validator, name, db: Session, model, *, required=True, allow_null=False):
    """کلید خارجی: شناسه‌ی رکوردی که باید وجود داشته باشد؛ شیء را در v.out[name] می‌گذارد."""
    raw = v._raw(name)
    if raw is _MISSING:
        if required and not v.partial:
            v._error(name, MSG_REQUIRED)
        return
    if raw is None:
        if allow_null:
            v.out[name] = None
        else:
            v._error(name, MSG_NULL)
        return
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        v._error(name, f'تایپ نامعتبر. باید pk ارسال می شد اما {_type_name(raw)} ارسال شده است.')
        return
    try:
        key = int(raw)
    except (TypeError, ValueError):
        v._error(name, f'تایپ نامعتبر. باید pk ارسال می شد اما {_type_name(raw)} ارسال شده است.')
        return
    obj = db.get(model, key) if abs(key) <= 9223372036854775807 and key <= MAX_INT else None
    if obj is None:
        v._error(name, f'pk نامعتبر "{raw}" - این Object وجود ندارد')
        return
    v.out[name] = obj


def pk_list(v: Validator, name, db: Session, model, *, required=False):
    """لیست کلیدهای خارجی (ManyToMany)؛ آبجکت‌های یکتا به‌ترتیب ورود در v.out[name] می‌آیند."""
    raw = v._raw(name)
    if raw is _MISSING:
        if required and not v.partial:
            v._error(name, MSG_REQUIRED)
        return
    if raw is None:
        v._error(name, MSG_NULL)
        return
    if isinstance(raw, str) or not hasattr(raw, '__iter__'):
        v._error(name, f'باید یک لیست از مقادیر ارسال شود اما یک «{_type_name(raw)}» دریافت شد.')
        return
    items, seen = [], set()
    for item in list(raw):
        if isinstance(item, bool) or not isinstance(item, (int, str)):
            v._error(name, f'تایپ نامعتبر. باید pk ارسال می شد اما {_type_name(item)} ارسال شده است.')
            return
        try:
            key = int(item)
        except (TypeError, ValueError):
            v._error(name, f'تایپ نامعتبر. باید pk ارسال می شد اما {_type_name(item)} ارسال شده است.')
            return
        obj = db.get(model, key) if abs(key) <= MAX_INT else None
        if obj is None:
            v._error(name, f'pk نامعتبر "{item}" - این Object وجود ندارد')
            return
        if obj.id not in seen:
            seen.add(obj.id)
            items.append(obj)
    v.out[name] = items
