# -*- coding: utf-8 -*-
"""
صحت‌سنجی گواهینامه (QR):

  GET /api/verify/<کد>/                         عمومی؛ وضعیت و مشخصات گواهینامه
  GET /api/classmgmt/certificate/enrollment/<id>/   مدیر کل/مسئول آموزش؛ کد و QR گواهینامه‌ی یک ثبت‌نام (برای چاپ از پنل)
"""
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import certificates as certs
from ..auth import Principal
from ..common import detail_error
from ..db import get_db
from ..models import Certificate, Class, Enrollment, Lesson, Member
from ..permissions import branch_allowed, officer_scope, require_staff

router = APIRouter()

# محدودیت ساده برای جلوگیری از حدس زدن کد: ۳۰ درخواست در دقیقه برای هر IP
_HITS: dict[str, deque] = defaultdict(deque)
_LIMIT, _WINDOW = 30, 60


def _too_many(request: Request) -> bool:
    ip = request.client.host if request.client else '?'
    now = time.time()
    q = _HITS[ip]
    while q and now - q[0] > _WINDOW:
        q.popleft()
    if len(q) >= _LIMIT:
        return True
    q.append(now)
    return False


def _nostore(body, status=200):
    return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store'})


@router.get('/api/verify/{code}/')
def verify(code: str, request: Request, db: Session = Depends(get_db)):
    if _too_many(request):
        return _nostore({'status': 'rate_limited', 'detail': 'درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کنید.'}, 429)
    norm = certs.normalize_code(code)
    cert = db.scalars(select(Certificate).where(Certificate.code == norm)).first() if norm else None
    if cert is None:
        return _nostore({'status': 'not_found'}, 404)
    return _nostore(certs.public_view(db, cert))


@router.get('/api/classmgmt/certificate/enrollment/{enrollment_id:int}/')
def staff_certificate_code(enrollment_id: int, request: Request, db: Session = Depends(get_db),
                           p: Principal = Depends(require_staff)):
    enr = db.get(Enrollment, enrollment_id) if abs(enrollment_id) <= 2147483647 else None
    klass = db.get(Class, enr.class_obj_id) if enr is not None and enr.class_obj_id else None
    if enr is None or klass is None:
        raise detail_error('ثبت‌نام پیدا نشد.')
    if not branch_allowed(officer_scope(db, p), klass.branch):
        raise detail_error('این ثبت‌نام مربوط به شعبه‌ی شما نیست.')
    if enr.absent or enr.score is None or enr.score <= certs.PASS_SCORE:
        raise detail_error('شرایط دریافت مدرک برای این ثبت‌نام برقرار نیست.')
    lesson = db.get(Lesson, klass.lesson_id) if klass.lesson_id else None
    if lesson is not None and lesson.no_certificate:
        raise detail_error('برای این درس گواهینامه صادر نمی‌شود.')
    member = db.get(Member, enr.member_id)
    return _nostore(certs.cert_payload(request, certs.issue_for_enrollment(db, member, enr, klass)))
