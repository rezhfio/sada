# -*- coding: utf-8 -*-
"""
گواهینامه با کد صحت‌سنجی و QR.

هر گواهینامه (کلاس یا آزمون آزاد) یک کد یکتا و غیرقابل‌حدس می‌گیرد؛ QR به صفحه‌ی عمومی /verify/<کد> می‌رود
که صحت گواهینامه را از روی دیتابیس همین سایت نشان می‌دهد.
"""
import re
import secrets

import segno
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import PUBLIC_BASE_URL
from .enroll_snapshot import duration_hours_raw
from .utils import gregorian_to_jalali
from .models import AcademicTerm, Certificate, Class, Enrollment, Lesson, PlacementAttempt, User

# بدون حروف/ارقام شبیه هم (O/0 ، I/1/L)
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
PASS_SCORE = 74          # نمره‌ی قبولی: بیشتر از ۷۴


def new_code() -> str:
    raw = ''.join(secrets.choice(ALPHABET) for _ in range(12))
    return f'{raw[:4]}-{raw[4:8]}-{raw[8:]}'


def normalize_code(text: str) -> str | None:
    """کد را از ورودی کاربر (با/بدون خط تیره، حروف کوچک) به شکل استاندارد درمی‌آورد؛ نامعتبر = None."""
    raw = re.sub(r'[\s\-_]', '', (text or '')).upper()
    if len(raw) != 12 or any(ch not in ALPHABET for ch in raw):
        return None
    return f'{raw[:4]}-{raw[4:8]}-{raw[8:]}'


def base_url(request) -> str:
    return PUBLIC_BASE_URL or str(request.base_url).rstrip('/')


def verify_url(request, code: str) -> str:
    return f'{base_url(request)}/verify/{code}'


def qr_svg(url: str) -> str:
    """QR به‌صورت SVG درون‌خطی (رنگ سرمه‌ای سازمان؛ اندازه با CSS تعیین می‌شود)."""
    return segno.make(url, error='m').svg_inline(scale=1, border=0, dark='#0b3b3d', light='#ffffff', omitsize=True)


def mask_national_id(nid: str) -> str:
    nid = (nid or '').strip()
    return nid[:3] + '*' * max(len(nid) - 5, 0) + nid[-2:] if len(nid) >= 6 else '*' * len(nid)


def _term_date(term, key):
    d = ((term.classes or {}).get(key) if term is not None else None) or {}
    try:
        return f"{term.year}/{int(d['m']):02d}/{int(d['d']):02d}"
    except (KeyError, TypeError, ValueError):
        return None


def _full_name(db: Session, member) -> str:
    user = db.get(User, member.user_id) if member.user_id else None
    return f'{user.first_name} {user.last_name}'.strip() if user else ''


def _create(db: Session, **kw) -> Certificate:
    for _ in range(5):
        cert = Certificate(code=new_code(), **kw)
        try:
            with db.begin_nested():
                db.add(cert)
                db.flush()
            return cert
        except IntegrityError:
            existing = None
            if kw.get('enrollment_id'):
                existing = db.scalars(select(Certificate).where(Certificate.enrollment_id == kw['enrollment_id'])).first()
            elif kw.get('attempt_id'):
                existing = db.scalars(select(Certificate).where(Certificate.attempt_id == kw['attempt_id'])).first()
            if existing is not None:      # هم‌زمان کس دیگری ساخته؛ همان را برگردان
                return existing
    raise RuntimeError('ساخت کد صحت‌سنجی ممکن نشد.')


def issue_for_enrollment(db: Session, member, enrollment: Enrollment, klass: Class) -> Certificate:
    cert = db.scalars(select(Certificate).where(Certificate.enrollment_id == enrollment.id)).first()
    if cert is not None:
        return cert
    term = db.get(AcademicTerm, klass.term_id) if klass.term_id else None
    hours = duration_hours_raw(klass)
    cert = _create(db, kind='class', enrollment_id=enrollment.id, member_id=member.id,
                   full_name=_full_name(db, member), national_id=member.national_id or '',
                   course=klass.name or '', branch=klass.branch or '', class_type=klass.class_type or '',
                   hours=round(hours) if hours is not None else None,
                   start_date=_term_date(term, 'start'), end_date=_term_date(term, 'end'))
    db.commit()
    return cert


def issue_for_free_attempt(db: Session, member, attempt: PlacementAttempt, date_text: str) -> Certificate:
    cert = db.scalars(select(Certificate).where(Certificate.attempt_id == attempt.id)).first()
    if cert is not None:
        return cert
    cert = _create(db, kind='free', attempt_id=attempt.id, member_id=member.id,
                   full_name=_full_name(db, member), national_id=member.national_id or '',
                   course=attempt.lesson_name or '', branch=attempt.branch or '', class_type='آزمون آزاد',
                   hours=None, start_date=date_text, end_date=date_text)
    db.commit()
    return cert


def cert_payload(request, cert: Certificate) -> dict:
    url = verify_url(request, cert.code)
    return {'verify_code': cert.code, 'verify_url': url, 'qr_svg': qr_svg(url)}


def state_of(db: Session, cert: Certificate) -> str:
    """valid | revoked | invalid  (نامعتبر = شرایط صدور دیگر برقرار نیست؛ مثل تغییر نمره یا حذف ثبت‌نام)."""
    if cert.revoked:
        return 'revoked'
    if cert.kind == 'class':
        enr = db.get(Enrollment, cert.enrollment_id) if cert.enrollment_id else None
        if enr is None or enr.absent or enr.score is None or enr.score <= PASS_SCORE:
            return 'invalid'
        klass = db.get(Class, enr.class_obj_id) if enr.class_obj_id else None
        lesson = db.get(Lesson, klass.lesson_id) if klass is not None and klass.lesson_id else None
        if lesson is not None and lesson.no_certificate:
            return 'invalid'
        return 'valid'
    att = db.get(PlacementAttempt, cert.attempt_id) if cert.attempt_id else None
    if att is None or att.status != 'passed':
        return 'invalid'
    lesson = db.get(Lesson, att.lesson_id) if att.lesson_id else None
    return 'invalid' if lesson is not None and lesson.no_certificate else 'valid'


def public_view(db: Session, cert: Certificate) -> dict:
    """فقط اطلاعات لازم برای تأیید؛ بدون نمره و با کد ملی نیمه‌پنهان."""
    return {
        'status': state_of(db, cert), 'code': cert.code, 'full_name': cert.full_name,
        'national_id': mask_national_id(cert.national_id), 'course': cert.course, 'branch': cert.branch,
        'class_type': cert.class_type, 'hours': cert.hours, 'start_date': cert.start_date, 'end_date': cert.end_date,
        'issued_at': '%d/%02d/%02d' % gregorian_to_jalali(cert.issued_at.year, cert.issued_at.month, cert.issued_at.day)
        if cert.issued_at else None,
    }
