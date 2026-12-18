# -*- coding: utf-8 -*-
"""
نظرسنجی‌ها (feedback/views.py جنگو، بخش نظرسنجی). همه‌ی آدرس‌ها زیر /api/feedback/ هستند:

نظرسنجی کلی کلاس (قالب مشترک):
  GET/PATCH  class-survey/                       عنوان/توضیحات + سؤال‌ها (خواندن: هر کاربر واردشده)
  CRUD       class-survey/questions/ (+reorder/) سؤال‌های قالب (مدیر/مسئول آموزش)
شرکت دانش‌پژوه:
  GET   class-survey/my-status/ ، my-seminars/ ؛  POST class-survey/submit/ ؛  GET certificate/<enrollment_id>/
گزارش‌ها:
  GET   class-survey/summary/ ، class-survey/results/
نظرسنجی هر کلاس:
  GET class-survey/classes/<id>/ ؛ POST/DELETE class-survey/classes/<id>/customize/ ؛ GET class-survey/customized-classes/
  CRUD class-survey/class-questions/ (+reorder/)
توجه: این router باید «قبل از» router انتقادات (feedback) در main.py بیاید.
"""
import datetime  # noqa: F401

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete as sa_delete, func, select, update as sa_update
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import certificates as certs
from .. import section_access, vfields
from ..auth import Principal, require_login
from ..common import (
    MSG_NULL, MSG_REQUIRED, ApiError, Audit, Body, Validator, _MISSING, forbidden, iso, not_found, read_body,
)
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..enroll_snapshot import duration_hours_raw
from ..models import (
    AcademicTerm, Class, ClassSurvey, ClassSurveyQuestion, ClassSurveyResponse, Enrollment, Lesson, Seminar,
    SeminarEnrollment, GeneralSurvey, GeneralSurveyQuestion, GeneralSurveyResponse,
)
from ..permissions import (
    ROLE_OFFICER, canonical_branch_name, member_of, officer_branch_name, require_manager, require_staff, same_branch,
    staff_role,
)
from ..survey_core import (
    check_question_options, class_questions, effective_questions, list_error, load_survey, option_list,
    question_out, snapshot_answers, template_questions,
)
from .classmgmt_classes import _not_allowed
from .classmgmt_site import _utc_iso

router = APIRouter(prefix='/api/feedback/class-survey')
cert_router = APIRouter(prefix='/api/feedback')
general_router = APIRouter(prefix='/api/feedback/general-surveys')

NOT_MEMBER_STATUS = 'فقط دانش‌پژوه به این بخش دسترسی دارد.'
NOT_MEMBER_SUBMIT = 'فقط دانش‌پژوه می‌تواند در نظرسنجی شرکت کند.'
MAX_INT = 2147483647
STANDARD_VOTES = ['خیلی خوب', 'خوب', 'متوسط', 'بد', 'خیلی بد']
MAX_TEXT_ANSWERS = 50
NOT_LIST_MSG = 'باید یک لیست از مقادیر ارسال شود اما یک «{}» دریافت شد.'
INVALID_ORDER = 'فهرست سؤال‌ها برای تغییر ترتیب معتبر نیست.'


def _small_int(value):
    """شناسه‌ی قابل‌جستجو در پایگاه (بیرون از بازه‌ی int32 = وجود ندارد)."""
    return value if isinstance(value, int) and abs(value) <= MAX_INT else None


def _get_or_none(db, model, pk):
    key = _small_int(pk)
    return db.get(model, key) if key is not None else None


# ===========================================================================
# اعتبارسنجی سؤال (سریالایزر سؤال در DRF)
# ===========================================================================
def _validate_question(body: Body, instance=None, with_class=False):
    """
    text/kind/options (+ class_id در سؤال اختصاصی). خروجی: (out, class_id).
    قاعده‌های گزینه در validate() اعمال می‌شود، یعنی بعد از خطاهای فیلدها و با خطای لیستی.
    """
    v = Validator(body, partial=instance is not None)
    v.char('text', max_length=500)
    vfields.choice(v, 'kind', ('choice', 'text'), default='choice')
    option_list(v, 'options')
    if with_class:
        vfields.integer(v, 'class_id', maximum=None)
    out = v.finish()
    return out


def _finish_question(out, instance):
    """قاعده‌های validate(): نوع تشریحی → بدون گزینه؛ تستی → ۲ تا ۱۰ گزینه‌ی یکتا."""
    kind = out.get('kind', instance.kind if instance else 'choice')
    options = out.get('options', list(instance.options) if instance else [])
    out['options'] = check_question_options(kind, options)
    return out


# ===========================================================================
# عنوان/توضیحات نظرسنجی کلی
# ===========================================================================
def _survey_out(db, survey):
    return {
        'title': survey.title, 'description': survey.description,
        'questions': [question_out(q) for q in template_questions(db)],
        'updated_at': iso(survey.updated_at),
    }


@router.get('/')
def survey_get(db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    return _survey_out(db, load_survey(db))


@router.patch('/')
def survey_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal = Depends(require_manager)):
    survey = load_survey(db)
    old_title, old_description = survey.title, survey.description
    v = Validator(body, partial=True)
    v.char('title', max_length=200)
    v.char('description', max_length=1000, allow_blank=True)
    out = v.finish()
    for key, value in out.items():
        setattr(survey, key, value)
    db.commit()
    changes = []
    if survey.title != old_title:
        changes.append({'field': 'عنوان نظرسنجی', 'old': old_title, 'new': survey.title})
    if survey.description != old_description:
        changes.append({'field': 'توضیحات نظرسنجی', 'old': old_description, 'new': survey.description})
    if changes:
        audit_mod.record(request, 'survey', 'survey_update', 'ویرایش عنوان/توضیحات نظرسنجی کلی',
                         target_type='نظرسنجی', changes=changes)
    return _survey_out(db, survey)


@router.put('/')
@router.post('/')
@router.delete('/')
def survey_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


# ===========================================================================
# سؤال‌های قالب مشترک
# ===========================================================================
def _q_audit(request):
    return Audit(request, 'survey', 'سؤال نظرسنجی', label_func=lambda q: (q.text or '')[:60],
                 branch_func=lambda q: '', skip=('survey_id',))


def _template_q_or_404(db, pk):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    q = _get_or_none(db, ClassSurveyQuestion, key)
    if q is None or q.survey_id != 1:
        raise not_found('ClassSurveyQuestion')
    return q


@router.get('/questions/')
def q_list(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return [question_out(q) for q in template_questions(db)]


@router.post('/questions/')
def q_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
             p: Principal = Depends(require_manager)):
    out = _finish_question(_validate_question(body), None)
    load_survey(db)
    last = db.scalar(select(func.max(ClassSurveyQuestion.order)).where(ClassSurveyQuestion.survey_id == 1)) or 0
    q = ClassSurveyQuestion(survey_id=1, order=last + 1, **out)
    db.add(q)
    db.commit()
    _q_audit(request).create(q, 'survey_question_create', 'افزودن سؤال نظرسنجی')
    return JSONResponse(question_out(q), status_code=201)


@router.post('/questions/reorder/')
def q_reorder(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
              p: Principal = Depends(require_manager)):
    items = template_questions(db)
    ids = body.data.get('ids')
    if not _valid_order(ids, {q.id for q in items}):
        raise ApiError({'detail': INVALID_ORDER}, 400)
    for position, qid in enumerate(ids, start=1):
        db.execute(sa_update(ClassSurveyQuestion).where(ClassSurveyQuestion.id == qid).values(order=position))
    db.commit()
    audit_mod.record(request, 'survey', 'survey_question_reorder', 'تغییر ترتیب سؤال‌های نظرسنجی',
                     target_type='سؤال نظرسنجی')
    db.expire_all()
    return [question_out(q) for q in template_questions(db)]


def _valid_order(ids, current):
    """فهرست شناسه‌ها باید دقیقاً همه‌ی سؤال‌های فعلی باشد (بدون تکرار)."""
    if not isinstance(ids, list):
        return False
    try:
        return len(ids) == len(set(ids)) and set(ids) == current
    except TypeError:
        return False


@router.get('/questions/reorder/')
@router.put('/questions/reorder/')
@router.patch('/questions/reorder/')
@router.delete('/questions/reorder/')
def q_reorder_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


@router.get('/questions/{pk}/')
def q_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return question_out(_template_q_or_404(db, pk))


@router.patch('/questions/{pk}/')
def q_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
            p: Principal = Depends(require_manager)):
    q = _template_q_or_404(db, pk)
    audit = _q_audit(request)
    audit.before(q)
    out = _finish_question(_validate_question(body, q), q)
    for key, value in out.items():
        setattr(q, key, value)
    db.commit()
    audit.update(db, q, 'survey_question_update', 'ویرایش سؤال نظرسنجی')
    return question_out(q)


@router.delete('/questions/{pk}/')
def q_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    q = _template_q_or_404(db, pk)
    audit = _q_audit(request)
    audit.before(q)
    db.delete(q)
    db.commit()
    audit.delete('survey_question_delete', 'حذف سؤال نظرسنجی')
    return Response(status_code=204)


@router.put('/questions/{pk}/')
@router.post('/questions/{pk}/')
def q_not_allowed(pk: str, request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


@router.put('/questions/')
@router.patch('/questions/')
@router.delete('/questions/')
def q_root_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)



# ===========================================================================
# شرکت دانش‌پژوه در نظرسنجی
# ===========================================================================
def _member_or_403(p: Principal, message):
    member = member_of(p)
    if member is None:
        raise forbidden(message)
    return member


def _classes_with_custom_questions(db):
    return set(db.scalars(select(ClassSurveyQuestion.class_obj_id).where(ClassSurveyQuestion.class_obj_id.is_not(None))))


@router.get('/my-status/')
def my_status(db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    """وضعیت شرکت دانش‌پژوه؛ required=False یعنی هیچ سؤالی وجود ندارد و مدرک قفل نمی‌شود."""
    member = _member_or_403(p, NOT_MEMBER_STATUS)
    completed = list(db.scalars(
        select(ClassSurveyResponse.enrollment_id).join(Enrollment, Enrollment.id == ClassSurveyResponse.enrollment_id)
        .where(Enrollment.member_id == member.id)
        .order_by(ClassSurveyResponse.submitted_at.desc(), ClassSurveyResponse.id.desc())))
    template_has = bool(template_questions(db))
    custom_ids = _classes_with_custom_questions(db)
    not_required = []
    rows = db.execute(select(Enrollment.id, Enrollment.class_obj_id).where(Enrollment.member_id == member.id)
                      .order_by(Enrollment.enrolled_at.desc())).all()
    for enrollment_id, class_id in rows:
        klass = db.get(Class, class_id) if class_id else None
        survey_off = klass is not None and not section_access.allowed_for_class(db, 'survey', klass)
        if survey_off or (not template_has and class_id not in custom_ids):
            not_required.append(enrollment_id)
    return {'required': template_has or bool(custom_ids), 'completed_enrollment_ids': completed,
            'not_required_enrollment_ids': not_required}


@cert_router.get('/certificate/{enrollment_id:int}/')
def certificate(enrollment_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    """اطلاعات مدرک؛ «قفل سمت سرور» نظرسنجی (نمره‌ی قبولی > ۷۴ و پر کردن نظرسنجی کلاس)."""
    member = _member_or_403(p, NOT_MEMBER_STATUS)
    enrollment = db.scalars(select(Enrollment).where(Enrollment.id == enrollment_id,
                                                      Enrollment.member_id == member.id)).first()
    klass = db.get(Class, enrollment.class_obj_id) if enrollment and enrollment.class_obj_id else None
    if enrollment is None or klass is None:
        raise ApiError({'detail': 'ثبت‌نام پیدا نشد.'}, 404)
    if enrollment.absent or enrollment.score is None or enrollment.score <= 74:
        raise forbidden('شرایط دریافت مدرک برای این کلاس برقرار نیست.')
    lesson = db.get(Lesson, klass.lesson_id) if klass.lesson_id else None
    if lesson is not None and lesson.no_certificate:
        raise forbidden('برای این درس گواهینامه صادر نمی‌شود.')
    # «دسترسی به بخش‌ها»: صدور گواهینامه‌ی این شعبه در این دوره خاموش است
    if not section_access.allowed_for_class(db, 'certificate', klass):
        raise forbidden(section_access.MESSAGES['certificate'])
    # نظرسنجیِ خاموش‌شده شرط دریافت مدرک نیست
    needs = (bool(template_questions(db)) or bool(class_questions(db, klass.id))) \
        and section_access.allowed_for_class(db, 'survey', klass)
    done = db.scalars(select(ClassSurveyResponse.id).where(ClassSurveyResponse.enrollment_id == enrollment.id)).first()
    if needs and done is None:
        raise ApiError({'detail': 'برای دریافت مدرک ابتدا نظرسنجی این کلاس را تکمیل کنید.',
                        'survey_required': True}, 403)
    term = db.get(AcademicTerm, klass.term_id) if klass.term_id else None
    return {
        'enrollment_id': enrollment.id, 'course': klass.name, 'branch': klass.branch,
        'class_type': klass.class_type, 'hours': duration_hours_raw(klass), 'score': enrollment.score,
        'term_year': getattr(term, 'year', None), 'term_order': getattr(term, 'order', None),
        **certs.cert_payload(request, certs.issue_for_enrollment(db, member, enrollment, klass)),   # کد صحت‌سنجی + QR
    }


@router.get('/my-seminars/')
def my_seminars(db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    member = _member_or_403(p, NOT_MEMBER_STATUS)
    has_questions = bool(template_questions(db))
    done = set(db.scalars(
        select(ClassSurveyResponse.seminar_enrollment_id)
        .join(SeminarEnrollment, SeminarEnrollment.id == ClassSurveyResponse.seminar_enrollment_id)
        .where(SeminarEnrollment.member_id == member.id)))
    items = []
    rows = db.execute(
        select(SeminarEnrollment, Seminar).join(Seminar, Seminar.id == SeminarEnrollment.seminar_id)
        .where(SeminarEnrollment.member_id == member.id).order_by(SeminarEnrollment.id)).all()
    for e, sem in rows:
        term = db.get(AcademicTerm, sem.term_id) if sem.term_id else None
        items.append({
            'id': e.id, 'seminar_name': sem.name, 'branch': sem.branch, 'class_type': sem.class_type,
            'term_order': getattr(term, 'order', None), 'term_year': getattr(term, 'year', None),
            'completed': e.id in done, 'required': has_questions,
        })
    return items


# ---------------------------------------------------------------------------
# ثبت پاسخ‌ها
# ---------------------------------------------------------------------------
def _answers_field(v: Validator):
    """ListField(child=DictField()) برای answers؛ خطای آیتم‌ها با شماره‌ی آیتم می‌آید."""
    raw = v._raw('answers')
    if raw is _MISSING:
        v._error('answers', MSG_REQUIRED)
    elif raw is None:
        v._error('answers', MSG_NULL)
    elif not isinstance(raw, (list, tuple)):
        v._error('answers', NOT_LIST_MSG.format(type(raw).__name__))
    else:
        errors = {}
        for i, item in enumerate(raw):
            if item is None:
                errors[str(i)] = [MSG_NULL]
            elif not isinstance(item, dict):
                errors[str(i)] = [f'باید دیکشنری از آیتم ها ارسال می شد، اما "{type(item).__name__}" ارسال شده است.']
        if errors:
            v.errors['answers'] = errors
        else:
            v.out['answers'] = list(raw)


def _validate_submit(body: Body):
    """ClassSurveySubmitSerializer: دو شناسه‌ی اختیاری + answers (لیستی از دیکشنری‌ها)."""
    v = Validator(body)
    vfields.integer(v, 'enrollment_id', maximum=None)
    vfields.integer(v, 'seminar_enrollment_id', maximum=None)
    _answers_field(v)
    return v.finish()


@router.post('/submit/')
def submit(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
           p: Principal = Depends(require_login)):
    member_obj = _member_or_403(p, NOT_MEMBER_SUBMIT)
    data = _validate_submit(body)
    enrollment_id, seminar_enrollment_id = data.get('enrollment_id'), data.get('seminar_enrollment_id')
    if bool(enrollment_id) == bool(seminar_enrollment_id):
        raise list_error('detail', 'دقیقاً یکی از enrollment_id یا seminar_enrollment_id لازم است.')
    if seminar_enrollment_id:
        questions = effective_questions(db, None)
    else:
        found = _get_or_none(db, Enrollment, enrollment_id)
        klass = db.get(Class, found.class_obj_id) if found is not None and found.class_obj_id else None
        if klass is not None and not section_access.allowed_for_class(db, 'survey', klass):
            raise forbidden(section_access.MESSAGES['survey'])
        questions = effective_questions(db, klass)
    if not questions:
        raise list_error('detail', 'نظرسنجی هنوز سؤالی ندارد.')
    try:
        snapshot = snapshot_answers(questions, data['answers'])
    except ValueError as e:
        raise list_error('detail', str(e))
    member_id = member_obj.id
    if seminar_enrollment_id:
        return _submit_seminar(request, db, member_id, seminar_enrollment_id, snapshot)
    enrollment = db.scalars(select(Enrollment).where(Enrollment.id == (_small_int(enrollment_id) or 0),
                                                      Enrollment.member_id == member_id)).first()
    if enrollment is None:
        raise ApiError({'detail': 'ثبت‌نام موردنظر پیدا نشد.'}, 404)
    klass = db.get(Class, enrollment.class_obj_id) if enrollment.class_obj_id else None
    lesson = db.get(Lesson, enrollment.lesson_id) if enrollment.lesson_id else None
    raw_branch = (klass.branch if klass else (lesson.branch if lesson else '')) or ''
    name = klass.name if klass else (lesson.name if lesson else '')
    already = ApiError({'detail': 'شما قبلاً در نظرسنجی این کلاس شرکت کرده‌اید.'}, 409)
    if db.scalars(select(ClassSurveyResponse.id).where(ClassSurveyResponse.enrollment_id == enrollment.id)).first():
        raise already
    db.add(ClassSurveyResponse(member_id=member_id, enrollment_id=enrollment.id, class_name=name,
                               branch=canonical_branch_name(db, raw_branch) or raw_branch, answers=snapshot))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise already
    audit_mod.record(request, 'survey', 'survey_submit', f'شرکت در نظرسنجی کلاس «{name}»',
                     target_type='نظرسنجی', target_label=name, branch=raw_branch)
    return JSONResponse({'detail': 'از شرکت شما در نظرسنجی سپاسگزاریم.'}, status_code=201)


def _submit_seminar(request, db, member_id, seminar_enrollment_id, snapshot):
    sem_enrollment = db.scalars(select(SeminarEnrollment).where(
        SeminarEnrollment.id == (_small_int(seminar_enrollment_id) or 0),
        SeminarEnrollment.member_id == member_id)).first()
    seminar = db.get(Seminar, sem_enrollment.seminar_id) if sem_enrollment and sem_enrollment.seminar_id else None
    if sem_enrollment is None or seminar is None:
        raise ApiError({'detail': 'ثبت‌نام موردنظر پیدا نشد.'}, 404)
    already = ApiError({'detail': 'شما قبلاً در نظرسنجی این سمینار شرکت کرده‌اید.'}, 409)
    if db.scalars(select(ClassSurveyResponse.id).where(
            ClassSurveyResponse.seminar_enrollment_id == sem_enrollment.id)).first():
        raise already
    db.add(ClassSurveyResponse(member_id=member_id, seminar_enrollment_id=sem_enrollment.id, class_name=seminar.name,
                               branch=canonical_branch_name(db, seminar.branch or '') or (seminar.branch or ''),
                               answers=snapshot))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise already
    audit_mod.record(request, 'survey', 'survey_submit', f'شرکت در نظرسنجی سمینار «{seminar.name}»',
                     target_type='نظرسنجی', target_label=seminar.name, branch=seminar.branch)
    return JSONResponse({'detail': 'از شرکت شما در نظرسنجی سپاسگزاریم.'}, status_code=201)


# ===========================================================================
# گزارش‌ها
# ===========================================================================
def _responses_ordered(db, *conds):
    """پاسخ‌های کلاسی از جدیدترین به قدیمی‌ترین (ترتیب Meta جنگو)."""
    return list(db.scalars(select(ClassSurveyResponse).where(*conds)
                           .order_by(ClassSurveyResponse.submitted_at.desc(), ClassSurveyResponse.id.desc())))


@router.get('/summary/')
def summary(branch: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    """گزارش کلی نظرسنجی‌های یک شعبه (یا «ملی» برای مدیر کل بدون branch)."""
    own = officer_choose_branch(db, p, branch)
    wanted = own if own is not None else (branch or '').strip()
    name = (canonical_branch_name(db, wanted) or wanted) if wanted else ''
    class_conds = [ClassSurveyResponse.branch == name] if name else []
    general_conds = [GeneralSurveyResponse.branch == name] if name else []
    class_resp = list(db.scalars(select(ClassSurveyResponse).where(*class_conds)))
    general_resp = list(db.scalars(select(GeneralSurveyResponse).where(*general_conds)))
    enrollments = {e.id: e for e in db.scalars(select(Enrollment).where(
        Enrollment.id.in_([r.enrollment_id for r in class_resp if r.enrollment_id] or [0])))}
    sem_enrollments = {e.id: e for e in db.scalars(select(SeminarEnrollment).where(
        SeminarEnrollment.id.in_([r.seminar_enrollment_id for r in class_resp if r.seminar_enrollment_id] or [0])))}
    held, voters = set(), set()
    votes = {label: 0 for label in STANDARD_VOTES}
    for r in class_resp:
        if r.seminar_enrollment_id:
            se = sem_enrollments.get(r.seminar_enrollment_id)
            held.add(('seminar', se.seminar_id if se else r.class_name))
        else:
            en = enrollments.get(r.enrollment_id)
            held.add(('class', en.class_obj_id if en and en.class_obj_id else r.class_name))
        voters.add(('m', r.member_id))
    for r in general_resp:
        held.add(('general', r.survey_id))
        voters.add(('m', r.member_id))
    for r in class_resp + general_resp:
        for a in r.answers:
            if a.get('kind') == 'choice' and a.get('answer') in votes:
                votes[a['answer']] += 1
    return {
        'branch': name, 'national': not name, 'surveys_held': len(held), 'voters': len(voters),
        'veryGood': votes['خیلی خوب'], 'good': votes['خوب'], 'average': votes['متوسط'],
        'bad': votes['بد'], 'veryBad': votes['خیلی بد'],
    }


def aggregate_results(questions, responses):
    """شمارش پاسخ‌ها: تستی = شمارش هر گزینه (گزینه‌ی ویرایش‌شده با پاسخ‌های قدیمی می‌ماند)، تشریحی = ۵۰ پاسخ آخر."""
    items = []
    for q in questions:
        entries = []
        for r in responses:
            for a in r.answers:
                if a.get('question_id') == q.id and (a.get('answer') or '').strip():
                    entries.append((a['answer'], r))
        item = {'id': q.id, 'text': q.text, 'kind': q.kind, 'answered': len(entries)}
        if q.kind == 'choice':
            counts = {label: 0 for label in q.options}
            for answer, _ in entries:
                counts[answer] = counts.get(answer, 0) + 1
            item['options'] = [{'label': label, 'count': count} for label, count in counts.items()]
        else:
            item['answers'] = [
                {'text': answer, 'class_name': getattr(r, 'class_name', ''), 'branch': getattr(r, 'branch', ''),
                 'submitted_at': _utc_iso(r.submitted_at)}
                for answer, r in entries[:MAX_TEXT_ANSWERS]
            ]
        items.append(item)
    return items


@router.get('/results/')
def results(class_id: str = '', seminar_id: str = '', branch: str = '', db: Session = Depends(get_db),
            p: Principal = Depends(require_staff)):
    conds = []
    if class_id:
        klass = db.get(Class, int(class_id)) if class_id.isdigit() and int(class_id) <= MAX_INT else None
        if klass is None:
            raise ApiError({'detail': 'کلاس پیدا نشد.'}, 404)
        conds.append(ClassSurveyResponse.enrollment_id.in_(select(Enrollment.id).where(Enrollment.class_obj_id == klass.id)))
        result_questions = effective_questions(db, klass)
    elif seminar_id:
        if not seminar_id.isdigit() or int(seminar_id) > MAX_INT or db.get(Seminar, int(seminar_id)) is None:
            raise ApiError({'detail': 'سمینار پیدا نشد.'}, 404)
        conds.append(ClassSurveyResponse.seminar_enrollment_id.in_(
            select(SeminarEnrollment.id).where(SeminarEnrollment.seminar_id == int(seminar_id))))
        result_questions = template_questions(db)
    else:
        result_questions = template_questions(db)
    if staff_role(p) == ROLE_OFFICER:
        own = canonical_branch_name(db, officer_choose_branch(db, p, branch))
        conds.append(ClassSurveyResponse.branch == own if own else ClassSurveyResponse.id.is_(None))
    else:
        wanted = (branch or '').strip()
        if wanted:
            conds.append(ClassSurveyResponse.branch == (canonical_branch_name(db, wanted) or wanted))
    responses = _responses_ordered(db, *conds)
    return {'participants': len(responses), 'questions': aggregate_results(result_questions, responses)}


# ===========================================================================
# نظرسنجی هر کلاس: قالب مشترک + سؤال‌های اختصاصی
# ===========================================================================
def _manageable_class(db, p, class_id):
    """کلاس قابل‌مدیریت؛ مسئول آموزش فقط شعبه‌ی خودش. (۴۰۴ «کلاس پیدا نشد.» / ۴۰۳ شعبه)"""
    text = str(class_id)
    klass = db.get(Class, int(text)) if text.isdigit() and int(text) <= MAX_INT else None
    if klass is None:
        raise ApiError({'detail': 'کلاس پیدا نشد.'}, 404)
    if not branch_allowed(officer_scope(db, p), klass.branch):
        raise forbidden('این کلاس مربوط به شعبه‌ی شما نیست.')
    return klass


@router.get('/customized-classes/')
def customized_classes(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return {'class_ids': sorted(_classes_with_custom_questions(db))}


@router.get('/classes/{class_id:int}/')
def class_survey(class_id: int, db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    klass = _get_or_none(db, Class, class_id)
    if klass is None:
        raise ApiError({'detail': 'کلاس پیدا نشد.'}, 404)
    survey = load_survey(db)
    return {
        'class_id': klass.id, 'class_name': klass.name, 'custom': bool(class_questions(db, klass.id)),
        'title': survey.title, 'description': survey.description,
        'questions': [question_out(q) for q in effective_questions(db, klass)],
    }


@router.post('/classes/{class_id:int}/customize/')
def customize(class_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    klass = _manageable_class(db, p, class_id)
    if class_questions(db, klass.id):
        raise ApiError({'detail': 'این کلاس از قبل سؤال اختصاصی دارد.'}, 409)
    for position, q in enumerate(template_questions(db), start=1):
        db.add(ClassSurveyQuestion(class_obj_id=klass.id, text=q.text, kind=q.kind, options=list(q.options),
                                   order=position))
    db.commit()
    audit_mod.record(request, 'survey', 'class_survey_customize', f'شخصی‌سازی نظرسنجی کلاس «{klass.name}»',
                     target_type='نظرسنجی', target_label=klass.name, branch=klass.branch)
    return JSONResponse({'detail': 'نظرسنجی این کلاس از قالب کپی شد و قابل ویرایش است.'}, status_code=201)


@router.delete('/classes/{class_id:int}/customize/')
def uncustomize(class_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    klass = _manageable_class(db, p, class_id)
    deleted = db.execute(sa_delete(ClassSurveyQuestion).where(ClassSurveyQuestion.class_obj_id == klass.id)).rowcount
    db.commit()
    if deleted:
        audit_mod.record(request, 'survey', 'class_survey_reset',
                         f'بازگشت نظرسنجی کلاس «{klass.name}» به قالب مشترک',
                         target_type='نظرسنجی', target_label=klass.name, branch=klass.branch)
    return Response(status_code=204)


@router.put('/classes/{class_id:int}/customize/')
@router.patch('/classes/{class_id:int}/customize/')
@router.get('/classes/{class_id:int}/customize/')
def customize_not_allowed(class_id: int, request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


# ---------------------------------------------------------------------------
# مدیریت سؤال‌های اختصاصی
# ---------------------------------------------------------------------------
def _scoped_class_questions(db, p, class_id=''):
    """سؤال‌های اختصاصی (با فیلتر class_id)؛ مسئول آموزش فقط کلاس‌های شعبه‌ی خودش."""
    stmt = select(ClassSurveyQuestion).where(ClassSurveyQuestion.class_obj_id.is_not(None))
    if class_id and str(class_id).isdigit() and int(class_id) <= MAX_INT:
        stmt = stmt.where(ClassSurveyQuestion.class_obj_id == int(class_id))
    rows = list(db.scalars(stmt.order_by(ClassSurveyQuestion.order, ClassSurveyQuestion.id)))
    scope = officer_scope(db, p)
    if scope is not None:
        branches = {c.id: c.branch for c in db.scalars(select(Class).where(
            Class.id.in_({q.class_obj_id for q in rows} or {0})))}
        rows = [q for q in rows if branch_allowed(scope, branches.get(q.class_obj_id))]
    return rows


def _cq_or_404(db, p, pk):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    for q in _scoped_class_questions(db, p):
        if q.id == key:
            return q
    raise not_found('ClassSurveyQuestion')


@router.get('/class-questions/')
def cq_list(class_id: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return [question_out(q) for q in _scoped_class_questions(db, p, class_id)]


@router.post('/class-questions/')
def cq_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
              p: Principal = Depends(require_staff)):
    out = _validate_question(body, None, with_class=True)
    class_id = out.pop('class_id', None)
    klass = _get_or_none(db, Class, class_id) if class_id else None
    if klass is None:
        raise list_error('class_id', 'کلاس مشخص نشده یا پیدا نشد.')
    out = _finish_question(out, None)
    if not branch_allowed(officer_scope(db, p), klass.branch):
        raise forbidden('این کلاس مربوط به شعبه‌ی شما نیست.')
    last = db.scalar(select(func.max(ClassSurveyQuestion.order)).where(ClassSurveyQuestion.class_obj_id == klass.id)) or 0
    q = ClassSurveyQuestion(class_obj_id=klass.id, order=last + 1, **out)
    db.add(q)
    db.commit()
    audit_mod.record(request, 'survey', 'class_survey_q_create', f'افزودن سؤال به نظرسنجی کلاس «{klass.name}»',
                     target_type='نظرسنجی', target_label=(q.text or '')[:60], branch=klass.branch)
    return JSONResponse(question_out(q), status_code=201)


@router.post('/class-questions/reorder/')
def cq_reorder(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
               p: Principal = Depends(require_staff)):
    klass = _manageable_class(db, p, body.data.get('class_id'))
    items = class_questions(db, klass.id)
    ids = body.data.get('ids')
    if not _valid_order(ids, {q.id for q in items}):
        raise ApiError({'detail': INVALID_ORDER}, 400)
    for position, qid in enumerate(ids, start=1):
        db.execute(sa_update(ClassSurveyQuestion).where(ClassSurveyQuestion.id == qid).values(order=position))
    db.commit()
    db.expire_all()
    return [question_out(q) for q in class_questions(db, klass.id)]


@router.get('/class-questions/reorder/')
@router.put('/class-questions/reorder/')
@router.patch('/class-questions/reorder/')
@router.delete('/class-questions/reorder/')
def cq_reorder_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


@router.get('/class-questions/{pk}/')
def cq_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return question_out(_cq_or_404(db, p, pk))


@router.patch('/class-questions/{pk}/')
def cq_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
             p: Principal = Depends(require_staff)):
    q = _cq_or_404(db, p, pk)
    out = _validate_question(body, q, with_class=True)
    out.pop('class_id', None)               # انتقال سؤال به کلاس دیگر مجاز نیست
    out = _finish_question(out, q)
    for key, value in out.items():
        setattr(q, key, value)
    db.commit()
    klass = db.get(Class, q.class_obj_id)
    audit_mod.record(request, 'survey', 'class_survey_q_update', f'ویرایش سؤال نظرسنجی کلاس «{klass.name}»',
                     target_type='نظرسنجی', target_label=(q.text or '')[:60], branch=klass.branch)
    return question_out(q)


@router.delete('/class-questions/{pk}/')
def cq_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    q = _cq_or_404(db, p, pk)
    klass = db.get(Class, q.class_obj_id)
    label = (q.text or '')[:60]
    db.delete(q)
    db.commit()
    audit_mod.record(request, 'survey', 'class_survey_q_delete', f'حذف سؤال از نظرسنجی کلاس «{klass.name}»',
                     target_type='نظرسنجی', target_label=label, branch=klass.branch)
    return Response(status_code=204)


@router.put('/class-questions/{pk}/')
@router.post('/class-questions/{pk}/')
def cq_not_allowed(pk: str, request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


@router.put('/class-questions/')
@router.patch('/class-questions/')
@router.delete('/class-questions/')
def cq_root_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)



# ---------------------------------------------------------------------------
# متد مجاز نیست (۴۰۵) برای مسیرهای فقط‌خواندنی/فقط‌ارسالی: اول دسترسی، بعد ۴۰۵ (مثل DRF)
# ---------------------------------------------------------------------------
def _register_405(r, path, methods, dependency):
    def view(request: Request, p: Principal = Depends(dependency)):
        return _not_allowed(request)
    r.add_api_route(path, view, methods=methods, include_in_schema=False)


for _path, _methods, _dep in (
    ('/my-status/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_login),
    ('/my-seminars/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_login),
    ('/submit/', ['GET', 'PUT', 'PATCH', 'DELETE'], require_login),
    ('/summary/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_staff),
    ('/results/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_staff),
    ('/customized-classes/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_staff),
    ('/classes/{class_id:int}/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_login),
):
    _register_405(router, _path, _methods, _dep)
_register_405(cert_router, '/certificate/{enrollment_id:int}/', ['POST', 'PUT', 'PATCH', 'DELETE'], require_login)


# ===========================================================================
# نظرسنجی‌های کلی (دلخواه) — /api/feedback/general-surveys/
# ===========================================================================
MAX_GENERAL_QUESTIONS = 50


def _validate_general_item(item):
    """GeneralQuestionInputSerializer: یک سؤال ورودی. خروجی (داده، خطا)."""
    if item is None:
        return None, [MSG_NULL]
    if not isinstance(item, dict):
        return None, {'non_field_errors': [f'داده نامعتبر. باید دیکشنری ارسال می شد، اما {type(item).__name__} ارسال شده است.']}
    v = Validator(Body(item, {}))
    vfields.integer(v, 'id', maximum=None)
    v.char('text', max_length=500)
    vfields.choice(v, 'kind', ('choice', 'text'), required=True)
    option_list(v, 'options')
    if v.errors:
        return None, v.errors
    out = v.out
    try:
        out['options'] = check_question_options(out['kind'], out.get('options', []))
    except ApiError as e:
        return None, e.payload
    return out, None


def _validate_general_survey(body: Body, partial=False):
    v = Validator(body, partial=partial)
    v.char('title', max_length=200)
    v.char('description', max_length=1000, allow_blank=True, required=False)
    vfields.boolean(v, 'is_active')
    raw = v._raw('questions')
    items = None
    if raw is _MISSING:
        pass
    elif raw is None:
        v._error('questions', MSG_NULL)
    elif not isinstance(raw, (list, tuple)):
        v.errors['questions'] = {'non_field_errors': [NOT_LIST_MSG.format(type(raw).__name__)]}
    else:
        items, errors = [], {}
        for i, item in enumerate(raw):
            data, err = _validate_general_item(item)
            if err:
                errors[str(i)] = err
            else:
                items.append(data)
        if errors:
            v.errors['questions'] = errors
        elif len(items) > MAX_GENERAL_QUESTIONS:
            v._error('questions', 'حداکثر ۵۰ سؤال در هر نظرسنجی مجاز است.')
    out = v.finish()
    out.pop('questions', None)
    return out, items


def _general_questions(db, survey_id):
    return list(db.scalars(select(GeneralSurveyQuestion).where(GeneralSurveyQuestion.survey_id == survey_id)
                           .order_by(GeneralSurveyQuestion.order, GeneralSurveyQuestion.id)))


def _general_out(db, s, is_staff):
    questions = _general_questions(db, s.id)
    return {
        'id': s.id, 'title': s.title, 'description': s.description, 'is_active': s.is_active,
        'created_at': iso(s.created_at), 'updated_at': iso(s.updated_at),
        'question_list': [question_out(q) for q in questions], 'question_count': len(questions),
        'response_count': (db.scalar(select(func.count()).select_from(GeneralSurveyResponse)
                                     .where(GeneralSurveyResponse.survey_id == s.id)) if is_staff else None),
    }


def _save_general_questions(db, survey, items):
    """سؤال با id موجود ویرایش، بدون id جدید و سؤال غایب حذف می‌شود؛ ترتیب = جایگاه در فهرست."""
    existing = {q.id: q for q in _general_questions(db, survey.id)}
    keep = set()
    for position, item in enumerate(items, start=1):
        q = existing.get(item.get('id'))
        if q is None:
            q = GeneralSurveyQuestion(survey_id=survey.id)
            db.add(q)
        q.text, q.kind, q.options, q.order = item['text'], item['kind'], item.get('options', []), position
        db.flush()
        keep.add(q.id)
    for qid, q in existing.items():
        if qid not in keep:
            db.delete(q)
    db.flush()


def _visible_general(db, p, pk):
    """get_object(): دانش‌پژوه فقط نظرسنجی فعالِ دارای سؤال را می‌بیند."""
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    s = _get_or_none(db, GeneralSurvey, key)
    if s is not None and staff_role(p) is None:
        has_q = db.scalars(select(GeneralSurveyQuestion.id).where(GeneralSurveyQuestion.survey_id == s.id)).first()
        if not s.is_active or has_q is None:
            s = None
    if s is None:
        raise not_found('GeneralSurvey')
    return s


@general_router.get('/')
def g_list(db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    stmt = select(GeneralSurvey).order_by(GeneralSurvey.created_at.desc(), GeneralSurvey.id.desc())
    staff = staff_role(p) is not None
    if not staff:
        mem = getattr(p, 'member', None)
        if mem is not None and not section_access.allowed_now(db, 'general_survey', mem.branch):
            return []      # «دسترسی به بخش‌ها»: نظرسنجی‌های عمومیِ این شعبه خاموش است
        stmt = stmt.where(GeneralSurvey.is_active.is_(True),
                          select(GeneralSurveyQuestion.id).where(GeneralSurveyQuestion.survey_id == GeneralSurvey.id).exists())
    return [_general_out(db, s, staff) for s in db.scalars(stmt)]


@general_router.post('/')
def g_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
             p: Principal = Depends(require_manager)):
    out, items = _validate_general_survey(body)
    s = GeneralSurvey(**out)
    db.add(s)
    db.flush()
    _save_general_questions(db, s, items or [])
    db.commit()
    audit_mod.record(request, 'survey', 'general_survey_create', f'ایجاد نظرسنجی کلی «{s.title}»',
                     target_type='نظرسنجی', target_label=s.title)
    return JSONResponse(_general_out(db, s, True), status_code=201)


@general_router.get('/my-status/')
def g_my_status(db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    member = _member_or_403(p, NOT_MEMBER_STATUS)
    ids = list(db.scalars(select(GeneralSurveyResponse.survey_id).where(GeneralSurveyResponse.member_id == member.id)
                          .order_by(GeneralSurveyResponse.submitted_at.desc(), GeneralSurveyResponse.id.desc())))
    return {'completed_survey_ids': ids}


@general_router.post('/my-status/')
@general_router.put('/my-status/')
@general_router.patch('/my-status/')
@general_router.delete('/my-status/')
def g_my_status_not_allowed(request: Request, p: Principal = Depends(require_login)):
    return _not_allowed(request)


@general_router.get('/{pk}/')
def g_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_login)):
    return _general_out(db, _visible_general(db, p, pk), staff_role(p) is not None)


def _g_update(pk, request, body, db, p, partial):
    s = _visible_general(db, p, pk)
    out, items = _validate_general_survey(body, partial)
    for key, value in out.items():
        setattr(s, key, value)
    if items is not None:
        _save_general_questions(db, s, items)
    db.commit()
    audit_mod.record(request, 'survey', 'general_survey_update', f'ویرایش نظرسنجی کلی «{s.title}»',
                     target_type='نظرسنجی', target_label=s.title)
    return _general_out(db, s, True)


@general_router.put('/{pk}/')
def g_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
          p: Principal = Depends(require_manager)):
    return _g_update(pk, request, body, db, p, False)


@general_router.patch('/{pk}/')
def g_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
            p: Principal = Depends(require_manager)):
    return _g_update(pk, request, body, db, p, True)


@general_router.delete('/{pk}/')
def g_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    s = _visible_general(db, p, pk)
    title = s.title
    db.execute(sa_delete(GeneralSurveyResponse).where(GeneralSurveyResponse.survey_id == s.id))
    db.execute(sa_delete(GeneralSurveyQuestion).where(GeneralSurveyQuestion.survey_id == s.id))
    db.delete(s)
    db.commit()
    audit_mod.record(request, 'survey', 'general_survey_delete', f'حذف نظرسنجی کلی «{title}»',
                     target_type='نظرسنجی', target_label=title)
    return Response(status_code=204)


@general_router.post('/{pk}/submit/')
def g_submit(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
             p: Principal = Depends(require_login)):
    member = _member_or_403(p, NOT_MEMBER_SUBMIT)
    if not section_access.allowed_now(db, 'general_survey', member.branch):
        raise forbidden(section_access.MESSAGES['general_survey'])
    survey = _visible_general(db, p, pk)
    v = Validator(body)
    _answers_field(v)
    data = v.finish()
    questions = _general_questions(db, survey.id)
    try:
        snapshot = snapshot_answers(questions, data['answers'])
    except ValueError as e:
        raise ApiError({'detail': str(e)}, 400)
    already = ApiError({'detail': 'شما قبلاً در این نظرسنجی شرکت کرده‌اید.'}, 409)
    if db.scalars(select(GeneralSurveyResponse.id).where(GeneralSurveyResponse.survey_id == survey.id,
                                                          GeneralSurveyResponse.member_id == member.id)).first():
        raise already
    db.add(GeneralSurveyResponse(survey_id=survey.id, member_id=member.id,
                                 branch=canonical_branch_name(db, member.branch or '') or (member.branch or ''),
                                 answers=snapshot))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise already
    audit_mod.record(request, 'survey', 'general_survey_submit', f'شرکت در نظرسنجی کلی «{survey.title}»',
                     target_type='نظرسنجی', target_label=survey.title, branch=member.branch)
    return JSONResponse({'detail': 'از شرکت شما در نظرسنجی سپاسگزاریم.'}, status_code=201)


@general_router.get('/{pk}/results/')
def g_results(pk: str, branch: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    survey = _visible_general(db, p, pk)
    conds = [GeneralSurveyResponse.survey_id == survey.id]
    wanted = (officer_choose_branch(db, p, branch) or branch or '').strip()
    if wanted:
        conds.append(GeneralSurveyResponse.branch == (canonical_branch_name(db, wanted) or wanted))
    responses = list(db.scalars(select(GeneralSurveyResponse).where(*conds).order_by(
        GeneralSurveyResponse.submitted_at.desc(), GeneralSurveyResponse.id.desc())))
    return {'id': survey.id, 'title': survey.title, 'participants': len(responses),
            'questions': aggregate_results(_general_questions(db, survey.id), responses)}


@general_router.put('/')
@general_router.patch('/')
@general_router.delete('/')
def g_not_allowed(request: Request, p: Principal = Depends(require_login)):
    return _not_allowed(request)


@general_router.post('/{pk}/')
def g_detail_post_not_allowed(pk: str, request: Request, p: Principal = Depends(require_login)):
    return _not_allowed(request)


@general_router.get('/{pk}/submit/')
@general_router.put('/{pk}/submit/')
@general_router.patch('/{pk}/submit/')
@general_router.delete('/{pk}/submit/')
@general_router.post('/{pk}/results/')
@general_router.put('/{pk}/results/')
@general_router.patch('/{pk}/results/')
@general_router.delete('/{pk}/results/')
def g_action_not_allowed(pk: str, request: Request, p: Principal = Depends(require_login)):
    return _not_allowed(request)
