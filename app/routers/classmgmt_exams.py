# -*- coding: utf-8 -*-
"""
آزمون‌های class_management جنگو (فایل placement.py):

  /api/classmgmt/placement/lessons|start|submit|records/   آزمون تعیین سطح
  /api/classmgmt/free/lessons|start|records/               آزمون آزاد
  /api/classmgmt/free/certificate/<id>/                    اطلاعات گواهینامه‌ی آزمون آزاد
  /api/classmgmt/class-exams/(start/)                      آزمون آنلاین کلاس‌ها
  /api/classmgmt/exam/reset/                               پاک‌کردن نتیجه (مدیر کل؛ مسئول آموزش برای شعبه‌ی خودش)

قوانین (یک‌بار شرکت، زمان، نمره‌دهی) سمت سرور اجرا می‌شود و پاسخ درست هرگز به مرورگر نمی‌رود.
"""
import datetime
import random

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import certificates as certs
from .. import section_access
from ..auth import Principal, current_principal
from ..common import TEHRAN, Body, read_body
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..exam_state import QUESTION_COUNT, class_exam_state, usable_questions, valid_options
from ..models import (
    AcademicTerm, Class, ClassSurvey, ClassSurveyQuestion, ClassSurveyResponse, Department, Enrollment, Lesson,
    Member, MemberBan, PlacementAttempt, Question, _now,
)
from ..permissions import NOT_AUTH, member_of, officer_branch_name, require_manager, require_staff, same_branch, staff_role
from ..utils import gregorian_to_jalali
from .classmgmt_classes import _not_allowed
from .classmgmt_site import _utc_iso

router = APIRouter(prefix='/api/classmgmt')

DURATION_MINUTES = 15        # مدت آزمون
GRACE_SECONDS = 30           # مهلت اضافه برای رسیدن درخواست ارسال (تأخیر شبکه)
PASS_ABOVE = 74              # قبولی: نمره بیشتر از ۷۴
MAX_VIOLATIONS = 3           # بعد از این تعداد تخلف، آزمون خودکار تمام می‌شود

KIND_PLACEMENT, KIND_CLASS, KIND_FREE = 'placement', 'class', 'free'
S_IN_PROGRESS, S_PASSED, S_FAILED, S_CANCELLED, S_DONE = 'in_progress', 'passed', 'failed', 'cancelled', 'done'
STATUS_LABEL = {S_IN_PROGRESS: 'در حال آزمون', S_PASSED: 'قبول', S_FAILED: 'مردود',
                S_CANCELLED: 'لغوشده (حذف درس/شعبه)', S_DONE: 'پایان‌یافته (آزمون کلاسی)'}

# دپارتمان‌هایی که آزمون تعیین سطح و آزاد ندارند
EXCLUDED_DEPARTMENTS = {'آشپزی', 'بافتنی', 'دوخت و دوز', 'هنر', 'فرش و گلیم'}
# دپارتمان‌هایی که فقط «آزمون آزاد» ندارند
FREE_EXCLUDED_DEPARTMENTS = {'فنی'}

CANCEL_MESSAGE = 'درس/کلاس یا شعبه‌ی این آزمون حذف شده است؛ آزمون شما پایان یافت و نمره‌ای ثبت نشد.'
KIND_TITLE = {KIND_PLACEMENT: 'آزمون تعیین سطح', KIND_FREE: 'آزمون‌های آزاد'}


def _login(p):
    """IsAuthenticated: کاربر واردنشده ← ۴۰۳ با پیام DRF."""
    if p is None:
        return JSONResponse({'detail': NOT_AUTH}, status_code=403)
    return None


def _detail(message, status, **extra):
    return JSONResponse({'detail': message, **extra}, status_code=status)


def _detail_with(message, status, extra):
    """مثل _detail ولی با دیکشنری (برای وقتی که کلیدی مثل status در خود داده هست)."""
    return JSONResponse({'detail': message, **extra}, status_code=status)


def _no_store(content, status=200):
    return JSONResponse(content, status_code=status, headers={'Cache-Control': 'no-store'})


def _pk(value):
    """مثل get(pk=...) جنگو: مقدار نامعتبر یا خارج از بازه ← None (یعنی پیدا نشد)."""
    try:
        v = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if abs(v) <= 2147483647 else None


def _exam_allowed(dept_name):
    return (dept_name or '').strip() not in EXCLUDED_DEPARTMENTS


def _free_allowed(dept_name, lesson):
    return (dept_name or '').strip() not in FREE_EXCLUDED_DEPARTMENTS and not lesson.no_certificate


def _banned(db: Session, member):
    return db.scalars(select(MemberBan.id).where(MemberBan.member_id == member.id)).first() is not None


# ===========================================================================
# موتور آزمون
# ===========================================================================
def _questions(db: Session, attempt):
    ids = [i['q'] for i in attempt.layout]
    return {q.id: q for q in db.scalars(select(Question).where(Question.id.in_(ids)))} if ids else {}


def _grade(db: Session, attempt):
    """نمره‌دهی از روی پاسخ‌های ذخیره‌شده؛ answers = {شناسه‌ی سؤال: جایگاه گزینه‌ی انتخاب‌شده}."""
    qs = _questions(db, attempt)
    answers = attempt.answers or {}
    correct = 0
    for item in attempt.layout:
        q = qs.get(item['q'])
        if q is None:
            continue
        pos = answers.get(str(item['q']))
        if not isinstance(pos, int) or not (0 <= pos < len(item['o'])):
            continue
        opts = valid_options(q)
        if opts is not None and opts[item['o'][pos]].get('is_correct'):
            correct += 1
    return correct


def _recompute_score(db: Session, e: Enrollment):
    """نمره‌ی نهایی ثبت‌نام: غایب ۰؛ کلاس با آزمون آنلاین: عملی + آزمون (فقط وقتی هر دو ثبت شده باشند)."""
    if e.absent:
        e.score = 0
        return
    cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
    if cls is not None and cls.has_online_exam:
        if e.practical_score is not None and e.exam_score is not None:
            e.score = e.practical_score + e.exam_score
        else:
            e.score = None


def finalize(db: Session, attempt, reason=''):
    """پایان‌دادن به آزمون (فقط یک بار): نمره می‌خورد و وضعیت قبول/مردود ثبت می‌شود."""
    if attempt.status != S_IN_PROGRESS:
        return attempt
    total = len(attempt.layout) or attempt.total_count or QUESTION_COUNT
    correct = _grade(db, attempt)
    score = round(correct * 100 / total)
    attempt.correct_count = correct
    attempt.total_count = total
    attempt.score = score
    if attempt.kind == KIND_CLASS:
        attempt.status = S_DONE          # آزمون کلاسی قبول/مردود ندارد
    else:
        attempt.status = S_PASSED if score > PASS_ABOVE else S_FAILED
    attempt.finished_at = _now()
    attempt.auto_submitted = reason
    db.flush()
    if attempt.kind == KIND_CLASS and attempt.enrollment_id:
        enr = db.get(Enrollment, attempt.enrollment_id)
        if enr is not None:
            enr.exam_score = round(correct * 50 / total)
            _recompute_score(db, enr)
    return attempt


def _is_orphan(db: Session, attempt):
    """درس (تعیین سطح) یا کلاس (آزمون کلاسی) این آزمون حذف شده؟"""
    if attempt.kind == KIND_CLASS:
        enr = db.get(Enrollment, attempt.enrollment_id) if attempt.enrollment_id else None
        return enr is None or enr.class_obj_id is None
    return attempt.lesson_id is None


def cancel_if_orphan(db: Session, attempt):
    """اگر وسط آزمون درس/کلاس حذف شده باشد، آزمون لغو می‌شود (نه قبول نه مردود)."""
    if attempt.status == S_CANCELLED:
        return True
    if attempt.status == S_IN_PROGRESS and _is_orphan(db, attempt):
        attempt.status = S_CANCELLED
        attempt.finished_at = _now()
        attempt.auto_submitted = 'lesson_deleted'
        db.flush()
        return True
    return False


def finalize_expired(db: Session, member):
    """آزمون‌های نیمه‌تمام یتیم را لغو و آن‌هایی که مهلتشان تمام شده را تمام می‌کند."""
    rows = list(db.scalars(select(PlacementAttempt).where(PlacementAttempt.member_id == member.id,
                                                          PlacementAttempt.status == S_IN_PROGRESS)))
    for a in rows:
        cancel_if_orphan(db, a)
    limit = _now() - datetime.timedelta(seconds=GRACE_SECONDS)
    for a in rows:
        if a.status == S_IN_PROGRESS and a.deadline < limit:
            finalize(db, a, 'timeout')
    db.commit()


def _exam_payload(db: Session, attempt):
    """سؤال‌های آزمون برای مرورگر: بدون هیچ نشانی از پاسخ درست."""
    qs = _questions(db, attempt)
    items = []
    for item in attempt.layout:
        q = qs.get(item['q'])
        if q is None:
            continue
        opts = valid_options(q) or []
        items.append({'id': q.id, 'text': q.text, 'options': [opts[i]['text'] for i in item['o']]})
    remaining = max(0, int((attempt.deadline - _now()).total_seconds()))
    return {
        'attempt_id': attempt.id, 'lesson': attempt.lesson_id, 'lesson_name': attempt.lesson_name,
        'remaining_seconds': remaining, 'kind': attempt.kind, 'questions': items,
        'answers': attempt.answers or {}, 'violations': attempt.violations,
    }


def _result(attempt):
    return {
        'attempt_id': attempt.id, 'lesson': attempt.lesson_id, 'lesson_name': attempt.lesson_name,
        'status': attempt.status, 'score': attempt.score, 'correct_count': attempt.correct_count,
        'total_count': attempt.total_count, 'passed': attempt.status == S_PASSED,
        'auto_submitted': attempt.auto_submitted, 'kind': attempt.kind,
        'exam_score': (round(attempt.correct_count * 50 / (attempt.total_count or QUESTION_COUNT))
                       if attempt.correct_count is not None else None),
    }


def _review(db: Session, attempt):
    """پاسخنامه‌ی آزمونِ تمام‌شده (به‌جز آزمون کلاسی)."""
    if attempt.kind == KIND_CLASS or attempt.status not in (S_PASSED, S_FAILED):
        return None
    qs = _questions(db, attempt)
    answers = attempt.answers or {}
    rows = []
    for item in attempt.layout:
        q = qs.get(item['q'])
        opts = valid_options(q) if q is not None else None
        if opts is None:
            continue
        shown = [opts[i] for i in item['o']]
        chosen = answers.get(str(item['q']))
        rows.append({
            'text': q.text, 'options': [o['text'] for o in shown],
            'chosen': chosen if isinstance(chosen, int) and 0 <= chosen < len(shown) else None,
            'correct': next((i for i, o in enumerate(shown) if o.get('is_correct')), None),
        })
    return rows


def _new_layout(questions):
    """۲۵ سؤال تصادفی + بُرزدن ترتیب سؤال‌ها و جای گزینه‌ها برای همین نفر."""
    layout = []
    for q in random.sample(questions, QUESTION_COUNT):
        order = list(range(len(valid_options(q))))
        random.shuffle(order)
        layout.append({'q': q.id, 'o': order})
    return layout


# ===========================================================================
# تعیین سطح / آزاد: فهرست درس‌ها
# ===========================================================================
def _lessons_view(kind, request: Request, db: Session, p):
    member = member_of(p) if p is not None else None
    attempts = {}
    if member is not None:
        finalize_expired(db, member)
        attempts = {a.lesson_id: a for a in db.scalars(select(PlacementAttempt).where(
            PlacementAttempt.member_id == member.id, PlacementAttempt.kind == kind))}
    rows = []
    branch = (request.query_params.get('branch') or '').strip()
    if branch:
        depts = {d.id: d.name for d in db.scalars(select(Department))}
        lessons = sorted(db.scalars(select(Lesson).where(Lesson.branch == branch)),
                         key=lambda l: (depts.get(l.department_id, ''), l.name, l.id))
        for les in lessons:
            dname = depts.get(les.department_id, '')
            if not _exam_allowed(dname) or (kind == KIND_FREE and not _free_allowed(dname, les)):
                continue
            a = attempts.get(les.id)
            rows.append({
                'id': les.id, 'name': les.name, 'department_name': dname, 'class_type': les.class_type,
                'branch': les.branch, 'available': len(usable_questions(db, les)) >= QUESTION_COUNT,
                'attempt_status': a.status if a else None, 'attempt_score': a.score if a else None,
            })
    return _no_store(rows)


@router.get('/placement/lessons/')
def placement_lessons(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    return _lessons_view(KIND_PLACEMENT, request, db, p)


@router.get('/free/lessons/')
def free_lessons(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    return _lessons_view(KIND_FREE, request, db, p)


@router.post('/placement/lessons/')
@router.put('/placement/lessons/')
@router.patch('/placement/lessons/')
@router.delete('/placement/lessons/')
@router.post('/free/lessons/')
@router.put('/free/lessons/')
@router.patch('/free/lessons/')
@router.delete('/free/lessons/')
def lessons_not_allowed(request: Request):
    return _not_allowed(request)      # AllowAny: بدون بررسی ورود


# ===========================================================================
# شروع آزمون تعیین سطح / آزاد
# ===========================================================================
def _start_view(kind, body: Body, request: Request, db: Session, p):
    if (r := _login(p)) is not None:
        return r
    title = KIND_TITLE[kind]
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوهان می‌توانند در آزمون تعیین سطح شرکت کنند.', 403)
    if _banned(db, member):
        return _detail('حساب شما محروم است و امکان شرکت در آزمون ندارید.', 403)
    pk = _pk(body.get('lesson'))
    lesson = db.get(Lesson, pk) if pk is not None else None
    if lesson is None:
        return _detail('درس پیدا نشد.', 404)
    dname = db.get(Department, lesson.department_id).name
    if not _exam_allowed(dname):
        return _detail('برای این درس آزمون برگزار نمی‌شود.', 400)
    if kind == KIND_FREE and not _free_allowed(dname, lesson):
        return _detail('برای این درس آزمون آزاد برگزار نمی‌شود.', 400)
    # «دسترسی به بخش‌ها»: آزمون تعیین سطح/آزادِ شعبه‌ی درس (یا شعبه‌ی خود دانش‌پژوه) در دوره‌ی جاری خاموش است
    skey = 'free_exam' if kind == KIND_FREE else 'placement_exam'
    if not section_access.allowed_now(db, skey, lesson.branch or member.branch):
        return _detail(section_access.MESSAGES[skey], 403)

    finalize_expired(db, member)
    existing = db.scalars(select(PlacementAttempt).where(
        PlacementAttempt.member_id == member.id, PlacementAttempt.lesson_id == lesson.id,
        PlacementAttempt.kind == kind)).first()
    if existing is not None:
        if existing.status == S_IN_PROGRESS:
            return _no_store(_exam_payload(db, existing))
        return _detail_with(f'شما قبلاً در {title} این درس شرکت کرده‌اید و فقط یک بار اجازه‌ی شرکت دارید.', 409,
                            {'already_taken': True, **_result(existing)})

    usable = usable_questions(db, lesson)
    if len(usable) < QUESTION_COUNT:
        return _detail('بانک سوالات این درس هنوز کامل نیست؛ آزمون آن فعلاً فعال نیست.', 400)

    attempt = PlacementAttempt(
        member_id=member.id, lesson_id=lesson.id, kind=kind, layout=_new_layout(usable), answers={},
        total_count=QUESTION_COUNT, lesson_name=lesson.name, department_name=dname, branch=lesson.branch,
        class_type=lesson.class_type, deadline=_now() + datetime.timedelta(minutes=DURATION_MINUTES))
    try:
        db.add(attempt)
        db.commit()
    except IntegrityError:
        db.rollback()        # دو درخواست هم‌زمان: دومی نباید آزمون دوم بسازد
        return _detail(f'شما قبلاً در {title} این درس شرکت کرده‌اید.', 409, already_taken=True)
    audit_mod.record(request, 'class', 'free_exam_start' if kind == KIND_FREE else 'placement_start',
                     f'شروع {title} درس «{lesson.name}»', target_type=title)
    return _no_store(_exam_payload(db, attempt))


@router.post('/placement/start/')
def placement_start(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal | None = Depends(current_principal)):
    return _start_view(KIND_PLACEMENT, body, request, db, p)


@router.post('/free/start/')
def free_start(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
               p: Principal | None = Depends(current_principal)):
    return _start_view(KIND_FREE, body, request, db, p)


# ===========================================================================
# ارسال پاسخ‌ها (برای هر سه نوع آزمون)
# ===========================================================================
@router.post('/placement/submit/')
def placement_submit(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                     p: Principal | None = Depends(current_principal)):
    if (r := _login(p)) is not None:
        return r
    member = member_of(p)
    if member is None:
        return _detail('دسترسی ندارید.', 403)
    pk = _pk(body.get('attempt'))
    attempt = db.scalars(select(PlacementAttempt).where(PlacementAttempt.id == pk,
                                                        PlacementAttempt.member_id == member.id)).first() \
        if pk is not None else None
    if attempt is None:
        return _detail('آزمون پیدا نشد.', 404)

    # درس/شعبه وسط آزمون حذف شده؟
    if cancel_if_orphan(db, attempt):
        db.commit()
        return _no_store({'cancelled': True, 'detail': CANCEL_MESSAGE, **_result(attempt)}, 410)

    if attempt.status != S_IN_PROGRESS:
        return _no_store({'finished': True, **_result(attempt), 'review': _review(db, attempt)})

    now = _now()
    in_time = now <= attempt.deadline + datetime.timedelta(seconds=GRACE_SECONDS)
    # پاسخ‌ها فقط تا پایان مهلت پذیرفته می‌شوند
    incoming = body.get('answers')
    if in_time and isinstance(incoming, dict):
        valid_ids = {str(i['q']): len(i['o']) for i in attempt.layout}
        merged = dict(attempt.answers or {})
        for k, v in incoming.items():
            k = str(k)
            if k in valid_ids and isinstance(v, int) and not isinstance(v, bool) and 0 <= v < valid_ids[k]:
                merged[k] = v
        attempt.answers = merged
    try:
        vio = int(body.get('violations') or 0)
    except (TypeError, ValueError):
        vio = 0
    attempt.violations = max(attempt.violations, min(max(vio, 0), 99))

    final = bool(body.get('final')) or not in_time
    if final:
        reason = str(body.get('reason') or '')[:40]
        if not in_time:
            reason = 'timeout'
        elif attempt.violations >= MAX_VIOLATIONS and not reason:
            reason = 'violations'
        finalize(db, attempt, reason)
        db.commit()
        kind_label = {KIND_CLASS: 'آزمون کلاسی', KIND_FREE: 'آزمون‌های آزاد'}.get(attempt.kind, 'آزمون تعیین سطح و پیش‌نیازها')
        action = {KIND_CLASS: 'class_exam_finish', KIND_FREE: 'free_exam_finish'}.get(attempt.kind, 'placement_finish')
        audit_mod.record(request, 'class', action,
                         f'پایان {kind_label} «{attempt.lesson_name}» - نمره {attempt.score}٪', target_type=kind_label)
        return _no_store({'finished': True, **_result(attempt), 'review': _review(db, attempt)})
    db.commit()
    return _no_store({'finished': False, 'remaining_seconds': max(0, int((attempt.deadline - now).total_seconds()))})


# ===========================================================================
# سوابق
# ===========================================================================
def _records_view(kind, request: Request, db: Session, p):
    if (r := _login(p)) is not None:
        return r
    cond = [PlacementAttempt.kind == kind, PlacementAttempt.status != S_IN_PROGRESS]
    if staff_role(p) is not None:
        # آزمون‌های نیمه‌تمامی که درسشان حذف شده، همین‌جا لغو و در سوابق دیده می‌شوند
        for orphan in list(db.scalars(select(PlacementAttempt).where(PlacementAttempt.status == S_IN_PROGRESS))):
            cancel_if_orphan(db, orphan)
        db.commit()
        nid = request.query_params.get('member_national_id')
        code = request.query_params.get('member_membership_code')
        if not nid and not code:
            return _no_store([])
        q = select(PlacementAttempt).join(Member, Member.id == PlacementAttempt.member_id).where(*cond)
        if nid:
            q = q.where(Member.national_id == nid)
        if code:
            q = q.where(Member.membership_code == code)
    else:
        member = member_of(p)
        if member is None:
            return _no_store([])
        finalize_expired(db, member)
        q = select(PlacementAttempt).where(*cond, PlacementAttempt.member_id == member.id)
    rows = list(db.scalars(q))
    rows.sort(key=lambda a: (a.finished_at is not None, a.finished_at or datetime.datetime.min, a.id), reverse=True)
    return _no_store([{
        'id': a.id, 'kind': a.kind, 'lesson': a.lesson_id, 'lesson_name': a.lesson_name,
        'department_name': a.department_name, 'branch': a.branch, 'class_type': a.class_type,
        'status': a.status, 'score': a.score, 'finished_at': _utc_iso(a.finished_at),
    } for a in rows])


@router.get('/placement/records/')
def placement_records(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    return _records_view(KIND_PLACEMENT, request, db, p)


@router.get('/free/records/')
def free_records(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    return _records_view(KIND_FREE, request, db, p)


# ===========================================================================
# گواهینامه‌ی آزمون آزاد
# ===========================================================================
@router.get('/free/certificate/{attempt_id:int}/')
def free_certificate(attempt_id: int, request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    if (r := _login(p)) is not None:
        return r
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوه به این بخش دسترسی دارد.', 403)
    a = db.scalars(select(PlacementAttempt).where(
        PlacementAttempt.id == attempt_id, PlacementAttempt.member_id == member.id,
        PlacementAttempt.kind == KIND_FREE, PlacementAttempt.status == S_PASSED)).first() \
        if abs(attempt_id) <= 2147483647 else None
    lesson = db.get(Lesson, a.lesson_id) if a is not None and a.lesson_id else None
    if a is None or (lesson is not None and lesson.no_certificate):
        return _detail('شرایط دریافت مدرک برای این آزمون برقرار نیست.', 403)
    fin = a.finished_at.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN) if a.finished_at \
        else datetime.datetime.now(TEHRAN)
    jy, jm, jd = gregorian_to_jalali(fin.year, fin.month, fin.day)
    date_text = f'{jy}/{jm:02d}/{jd:02d}'
    return _no_store({
        'attempt_id': a.id, 'course': a.lesson_name, 'department_name': a.department_name,
        'branch': a.branch, 'class_type': 'آزمون آزاد', 'score': a.score, 'date': date_text,
        **certs.cert_payload(request, certs.issue_for_free_attempt(db, member, a, date_text)),   # کد صحت‌سنجی + QR
    })


@router.post('/placement/records/')
@router.put('/placement/records/')
@router.patch('/placement/records/')
@router.delete('/placement/records/')
@router.post('/free/records/')
@router.put('/free/records/')
@router.patch('/free/records/')
@router.delete('/free/records/')
@router.get('/placement/start/')
@router.put('/placement/start/')
@router.patch('/placement/start/')
@router.delete('/placement/start/')
@router.get('/free/start/')
@router.put('/free/start/')
@router.patch('/free/start/')
@router.delete('/free/start/')
@router.get('/placement/submit/')
@router.put('/placement/submit/')
@router.patch('/placement/submit/')
@router.delete('/placement/submit/')
@router.post('/free/certificate/{attempt_id:int}/')
@router.put('/free/certificate/{attempt_id:int}/')
@router.patch('/free/certificate/{attempt_id:int}/')
@router.delete('/free/certificate/{attempt_id:int}/')
@router.post('/class-exams/')
@router.put('/class-exams/')
@router.patch('/class-exams/')
@router.delete('/class-exams/')
@router.get('/class-exams/start/')
@router.put('/class-exams/start/')
@router.patch('/class-exams/start/')
@router.delete('/class-exams/start/')
def exams_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    if (r := _login(p)) is not None:
        return r
    return _not_allowed(request)


# ===========================================================================
# آزمون کلاسی
# ===========================================================================
@router.get('/class-exams/')
def class_exams(db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    if (r := _login(p)) is not None:
        return r
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوهان به این بخش دسترسی دارند.', 403)
    finalize_expired(db, member)
    rows = []
    enrs = list(db.scalars(select(Enrollment).where(Enrollment.member_id == member.id,
                                                    Enrollment.class_obj_id.is_not(None))))
    enrs.sort(key=lambda e: (e.enrolled_at, e.id), reverse=True)
    depts = {d.id: d.name for d in db.scalars(select(Department))}
    for enr in enrs:
        cls = db.get(Class, enr.class_obj_id)
        if cls is None or not cls.has_online_exam:
            continue
        if not section_access.allowed_for_class(db, 'exam', cls):
            continue      # «دسترسی به بخش‌ها»: آزمونِ این شعبه/دوره خاموش است
        st, start, end, _a = class_exam_state(db, enr)
        term = db.get(AcademicTerm, cls.term_id) if cls.term_id else None
        rows.append({
            'enrollment_id': enr.id, 'class_name': cls.name, 'department_name': depts.get(cls.department_id, ''),
            'branch': cls.branch, 'term_order': term.order if term else None, 'state': st,
            'exam_start': start, 'exam_end': end, 'exam_score': enr.exam_score,
        })
    return _no_store(rows)


@router.post('/class-exams/start/')
def class_exam_start(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                     p: Principal | None = Depends(current_principal)):
    if (r := _login(p)) is not None:
        return r
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوهان می‌توانند در آزمون شرکت کنند.', 403)
    if _banned(db, member):
        return _detail('حساب شما محروم است و امکان شرکت در آزمون ندارید.', 403)
    pk = _pk(body.get('enrollment'))
    enr = db.scalars(select(Enrollment).where(Enrollment.id == pk, Enrollment.member_id == member.id)).first() \
        if pk is not None else None
    if enr is None:
        return _detail('ثبت‌نام پیدا نشد.', 404)
    cls = db.get(Class, enr.class_obj_id) if enr.class_obj_id else None
    if cls is None:
        return _detail('این کلاس دیگر وجود ندارد.', 404)
    if not cls.has_online_exam:
        return _detail('این کلاس آزمون آنلاین ندارد.', 400)
    if not section_access.allowed_for_class(db, 'exam', cls):
        return _detail(section_access.MESSAGES['exam'], 403)

    finalize_expired(db, member)
    enr = db.get(Enrollment, enr.id)
    st, start, end, attempt = class_exam_state(db, enr)
    if st == 'in_progress':
        return _no_store(_exam_payload(db, attempt))
    # قفل نظرسنجی: قبل از آزمون باید نظرسنجی همان کلاس پر شده باشد
    survey = db.get(ClassSurvey, 1)
    if survey is None:
        has_global = True      # جنگو در این حالت نظرسنجی را با سؤال‌های نمونه می‌سازد
    else:
        has_global = db.scalars(select(ClassSurveyQuestion.id).where(ClassSurveyQuestion.survey_id == 1)).first() is not None
    has_own = db.scalars(select(ClassSurveyQuestion.id).where(ClassSurveyQuestion.class_obj_id == cls.id)).first() is not None
    survey_on = section_access.allowed_for_class(db, 'survey', cls)     # نظرسنجیِ خاموش‌شده قفل آزمون نیست
    if survey_on and (has_global or has_own) and db.scalars(select(ClassSurveyResponse.id).where(
            ClassSurveyResponse.enrollment_id == enr.id)).first() is None:
        return _detail('برای شرکت در آزمون ابتدا باید نظرسنجی این کلاس را تکمیل کنید.', 403,
                       survey_required=True, enrollment=enr.id)
    msgs = {
        'taken': 'شما قبلاً در آزمون این کلاس شرکت کرده‌اید و فقط یک بار اجازه‌ی شرکت دارید.',
        'cancelled': 'آزمون شما در این کلاس لغو شده است.',
        'absent': 'به دلیل عدم حضور در کلاس، امکان شرکت در آزمون را ندارید.',
        'no_questions': 'بانک سوالات این درس هنوز کامل نیست؛ آزمون این کلاس فعلاً فعال نیست.',
        'no_term': 'زمان آزمون این کلاس در تقویم آموزشی مشخص نشده است.',
        'not_yet': f'زمان آزمون هنوز نرسیده است؛ آزمون از {start} شروع می‌شود.',
        'closed': f'زمان آزمون این کلاس تمام شده است (تا {end}).',
    }
    if st != 'open':
        return _detail(msgs.get(st, 'امکان شروع آزمون نیست.'), 409 if st == 'taken' else 403, state=st)

    lesson = db.get(Lesson, cls.lesson_id or enr.lesson_id)
    attempt = PlacementAttempt(
        member_id=member.id, lesson_id=lesson.id, enrollment_id=enr.id, kind=KIND_CLASS,
        layout=_new_layout(usable_questions(db, lesson)), answers={}, total_count=QUESTION_COUNT,
        lesson_name=cls.name, department_name=db.get(Department, cls.department_id).name, branch=cls.branch,
        class_type=cls.class_type, deadline=_now() + datetime.timedelta(minutes=DURATION_MINUTES))
    try:
        db.add(attempt)
        db.commit()
    except IntegrityError:
        db.rollback()
        return _detail('شما قبلاً در آزمون این کلاس شرکت کرده‌اید.', 409, state='taken')
    audit_mod.record(request, 'class', 'class_exam_start', f'شروع آزمون کلاسی «{cls.name}»', target_type='آزمون کلاسی')
    return _no_store(_exam_payload(db, attempt))


# ===========================================================================
# پاک‌کردن نتیجه‌ی آزمون (مدیر کل)
# ===========================================================================
@router.post('/exam/reset/')
def exam_reset(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
               p: Principal = Depends(require_staff)):
    pk = _pk(body.get('attempt'))
    a = db.scalars(select(PlacementAttempt).where(PlacementAttempt.id == pk,
                                                  PlacementAttempt.kind.in_([KIND_PLACEMENT, KIND_FREE]))).first() \
        if pk is not None else None
    if a is None or not branch_allowed(officer_scope(db, p), a.branch):
        return _detail('آزمون پیدا نشد.', 404)
    if a.status == S_IN_PROGRESS:
        return _detail('این آزمون هنوز در حال انجام است.', 400)
    kind_title = 'آزمون آزاد' if a.kind == KIND_FREE else 'آزمون تعیین سطح'
    old = STATUS_LABEL.get(a.status, a.status) + (f' - نمره {a.score}' if a.score is not None else '')
    label, branch = a.lesson_name, a.branch
    nid = db.get(Member, a.member_id).national_id
    db.delete(a)
    db.commit()
    audit_mod.record(request, 'class', 'exam_reset', f'پاک شدن نتیجه‌ی {kind_title} درس «{label}» برای شرکت مجدد',
                     target_type=kind_title, target_label=label, branch=branch or None, identifier=nid,
                     changes=[{'field': 'نتیجه', 'old': old, 'new': 'پاک شد (مجاز به شرکت مجدد)'}])
    return {'ok': True}


@router.get('/exam/reset/')
@router.put('/exam/reset/')
@router.patch('/exam/reset/')
@router.delete('/exam/reset/')
def exam_reset_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)
