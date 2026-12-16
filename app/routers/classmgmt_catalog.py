# -*- coding: utf-8 -*-
"""
مدیریت کلاس‌ها - بخش «کاتالوگ» (همان بخشی از class_management/views.py جنگو):

  /api/classmgmt/site-settings/          تنظیمات سراسری سایت (GET عمومی، PATCH کارکنان)
  /api/classmgmt/departments/            دپارتمان‌ها
  /api/classmgmt/lessons/                درس‌ها
  /api/classmgmt/my-lessons/             درس‌های مجاز مدرس
  /api/classmgmt/questions/              بانک سؤال (+ bulk)
  /api/classmgmt/question-submissions/   سؤالات درخواستیِ مدرس (+ approve / reject)
  /api/classmgmt/branch-departments/     دپارتمان‌های فعال در هر شعبه
  /api/classmgmt/teacher-permissions/    مجوز درج سؤال مدرس برای درس‌ها
"""
import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import vfields
from ..auth import Principal
from ..class_common import branch_key, fk_text, public_registration_enabled, scope_rows_to_officer, site_settings
from ..common import ApiError, Audit, Body, FieldError, Validator, detail_error, forbidden, iso, not_found, read_body
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..models import (
    BranchDepartment, Department, Employee, Lesson, Question, QuestionSubmission, SiteSettings, TeacherLessonPermission,
)
from ..permissions import (
    FORBIDDEN, NOT_AUTH, ROLE_MANAGER, ROLE_OFFICER, current_principal, officer_branch_name,
    read_open_write_manager, read_open_write_staff, require_staff, require_staff_or_teacher, same_branch, staff_role,
    teacher_employee,
)
from ..sections import require_perm
from ..utils import gregorian_to_jalali

router = APIRouter(prefix='/api/classmgmt')

CLASS_TYPES = ('حضوری', 'مجازی')
OFFICER_ONLY_OWN_BRANCH = 'شما فقط در شعبه‌ی خودتان می‌توانید ثبت یا ویرایش کنید.'


def _not_allowed(request: Request):
    """۴۰۵ فارسی مثل DRF (بعد از بررسی دسترسی)."""
    return JSONResponse({'detail': f'متد {request.method} مجاز نیست.'}, status_code=405)


def _get_or_404(db: Session, model, pk, name):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()          # DRF: شناسه‌ی غیرعددی ← «یافت نشد.»
    obj = db.get(model, key) if abs(key) <= 2147483647 else None
    if obj is None:
        raise not_found(name)
    return obj


def _int_or_none(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


# ===========================================================================
# تنظیمات سایت
# ===========================================================================
def settings_out(db: Session, s: SiteSettings):
    return {'registration_mode': s.registration_mode, 'public_registration_enabled': public_registration_enabled(db, s),
            'feedback_enabled': s.feedback_enabled}


@router.get('/site-settings/')
def site_settings_get(db: Session = Depends(get_db), p: Principal | None = Depends(read_open_write_staff)):
    return settings_out(db, site_settings(db))


@router.patch('/site-settings/')
def site_settings_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                        p: Principal | None = Depends(read_open_write_staff)):
    # کلید «انتقادات و پیشنهادات» فقط با مدیر کل است (در سرور اجبار می‌شود)
    if 'feedback_enabled' in body.data and staff_role(p) != ROLE_MANAGER:
        return JSONResponse({'detail': 'فقط مدیر کل می‌تواند بخش انتقادات و پیشنهادات را فعال/غیرفعال کند.'},
                            status_code=403)
    s = site_settings(db)
    v = Validator(body, True)
    vfields.choice(v, 'registration_mode', ('auto', 'open', 'closed'), default='auto')
    vfields.boolean(v, 'feedback_enabled', default=True)
    data = v.finish()
    labels = {'registration_mode': 'وضعیت دسترسی همگان به ثبت‌نام',
              'feedback_enabled': 'بخش انتقادات و پیشنهادات در سایت فعال است'}
    changes = []
    for name, value in data.items():
        before = getattr(s, name)
        if before != value:
            changes.append({'field': labels[name], 'old': str(before), 'new': str(value)})
        setattr(s, name, value)
    db.commit()
    if changes:
        audit_mod.record(request, 'settings', 'settings_update', 'تغییر تنظیمات سایت', target_type='تنظیمات',
                         changes=changes)
    return settings_out(db, s)


@router.put('/site-settings/')
@router.post('/site-settings/')
@router.delete('/site-settings/')
def site_settings_other(request: Request, p: Principal | None = Depends(read_open_write_staff)):
    return _not_allowed(request)


# ===========================================================================
# دپارتمان‌ها
# ===========================================================================
def department_out(d: Department):
    return {'id': d.id, 'name': d.name, 'class_type': d.class_type, 'placement_enabled': d.placement_enabled}


def _dept_audit(request):
    return Audit(request, 'class', 'دپارتمان', fk_text=fk_text)


def _validate_department(db, body: Body, instance=None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=100)
    vfields.choice(v, 'class_type', CLASS_TYPES, default='حضوری')
    vfields.boolean(v, 'placement_enabled', default=False)
    out = v.finish()
    if instance is not None:
        out = {k: x for k, x in out.items() if k in body.data}
    name = out.get('name', instance.name if instance else None)
    ctype = out.get('class_type', instance.class_type if instance else None)
    if name is not None and ctype is not None and ('name' in out or 'class_type' in out):
        q = select(Department.id).where(Department.name == name, Department.class_type == ctype)
        if instance is not None:
            q = q.where(Department.id != instance.id)
        if db.scalars(q).first() is not None:
            raise ApiError({'non_field_errors': ['فیلدهای name, class_type باید یک مجموعه یکتا باشند.']}, 400)
    return out


@router.get('/departments/')
def departments_list(class_type: str = '', db: Session = Depends(get_db)):
    q = select(Department)
    if class_type:
        q = q.where(Department.class_type == class_type)
    return [department_out(d) for d in sorted(db.scalars(q), key=lambda d: d.name)]


@router.post('/departments/')
def departments_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal | None = Depends(read_open_write_manager)):
    data = _validate_department(db, body)
    # دپارتمان‌های «زبان‌های خارجه» و «کامپیوتر» خودکار آزمون تعیین سطح دارند
    name = (data['name'] or '').replace('‌', ' ')
    if 'کامپیوتر' in name or 'زبان' in name:
        data['placement_enabled'] = True
    d = Department(**data)
    db.add(d)
    db.commit()
    _dept_audit(request).create(d, 'department_create', 'افزودن دپارتمان')
    return JSONResponse(department_out(d), status_code=201)


@router.get('/departments/{pk}/')
def departments_get(pk: str, db: Session = Depends(get_db)):
    return department_out(_get_or_404(db, Department, pk, 'Department'))


@router.patch('/departments/{pk}/')
def departments_patch(pk: str, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal | None = Depends(read_open_write_manager)):
    d = _get_or_404(db, Department, pk, 'Department')
    data = _validate_department(db, body, instance=d, partial=True)
    for key, value in data.items():
        setattr(d, key, value)
    db.commit()
    return department_out(d)


@router.delete('/departments/{pk}/')
def departments_delete(pk: str, request: Request, db: Session = Depends(get_db),
                       p: Principal | None = Depends(read_open_write_manager)):
    d = _get_or_404(db, Department, pk, 'Department')
    audit = _dept_audit(request)
    audit.before(d)
    db.delete(d)
    db.commit()
    audit.delete('department_delete', 'حذف دپارتمان')
    return Response(status_code=204)


@router.put('/departments/{pk}/')
@router.post('/departments/{pk}/')
def departments_not_allowed(pk: str, request: Request, p: Principal | None = Depends(read_open_write_manager)):
    return _not_allowed(request)


# ===========================================================================
# درس‌ها
# ===========================================================================
def lesson_out(db: Session, l: Lesson):
    dept = db.get(Department, l.department_id)
    return {'id': l.id, 'name': l.name, 'department': l.department_id, 'department_name': dept.name if dept else '',
            'class_type': l.class_type, 'branch': l.branch, 'sessions': l.sessions, 'description': l.description,
            'no_certificate': l.no_certificate}


def _lesson_sort_key(db):
    names = {d.id: d.name for d in db.scalars(select(Department))}
    return lambda l: (l.branch, names.get(l.department_id, ''), l.name)


def _lesson_audit(request):
    return Audit(request, 'class', 'درس', fk_text=fk_text)


def _validate_lesson(db, body: Body, instance=None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=200)
    vfields.pk(v, 'department', db, Department)
    vfields.choice(v, 'class_type', CLASS_TYPES, default='حضوری')
    v.char('branch', max_length=100)
    vfields.integer(v, 'sessions', minimum=0, allow_null=True)
    v.char('description', required=False, allow_blank=True, default='')
    vfields.boolean(v, 'no_certificate', default=False)
    out = v.finish()
    if instance is not None:
        out = {k: x for k, x in out.items() if k in body.data}
    # درس و دپارتمانش باید یک «نوع برگزاری» داشته باشند
    dept = out.get('department', db.get(Department, instance.department_id) if instance else None)
    ctype = out.get('class_type', instance.class_type if instance else 'حضوری')
    if dept is not None and dept.class_type != ctype:
        raise ApiError({'class_type': [f'نوع این درس باید «{dept.class_type}» باشد (مثل دپارتمانش).']}, 400)
    if 'department' in out:
        out['department_id'] = out.pop('department').id
    return out


def _lesson_for_write(db, p, pk):
    """مسئول آموزش فقط درس‌های شعبه‌ی خودش را می‌بیند (وگرنه ۴۰۴)."""
    l = _get_or_404(db, Lesson, pk, 'Lesson')
    if not branch_allowed(officer_scope(db, p), l.branch):
        raise not_found('Lesson')
    return l


def _officer_check_branch(db, p, branch):
    if not branch_allowed(officer_scope(db, p), branch):
        raise forbidden(OFFICER_ONLY_OWN_BRANCH)


@router.get('/lessons/')
def lessons_list(department: str = '', class_type: str = '', db: Session = Depends(get_db)):
    q = select(Lesson)
    if department:
        q = q.where(Lesson.department_id == (_int_or_none(department) or 0))
    if class_type:
        q = q.where(Lesson.class_type == class_type)
    return [lesson_out(db, l) for l in sorted(db.scalars(q), key=_lesson_sort_key(db))]


@router.post('/lessons/')
def lessons_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal | None = Depends(read_open_write_staff)):
    data = _validate_lesson(db, body)
    _officer_check_branch(db, p, data.get('branch'))
    if data.get('no_certificate'):
        require_perm(p, 'edu.lessons.nocert')
    l = Lesson(**data)
    db.add(l)
    db.commit()
    _lesson_audit(request).create(l, 'lesson_create', 'افزودن درس')
    return JSONResponse(lesson_out(db, l), status_code=201)


@router.get('/lessons/{pk}/')
def lessons_get(pk: str, db: Session = Depends(get_db)):
    return lesson_out(db, _get_or_404(db, Lesson, pk, 'Lesson'))


def _lessons_update(request, pk, body, db, p, partial):
    l = _lesson_for_write(db, p, pk)
    audit = _lesson_audit(request)
    audit.before(l)
    data = _validate_lesson(db, body, instance=l, partial=partial)
    if 'branch' in data:
        _officer_check_branch(db, p, data['branch'])
    if 'no_certificate' in data and data['no_certificate'] != l.no_certificate:
        require_perm(p, 'edu.lessons.nocert')
    for key, value in data.items():
        setattr(l, key, value)
    db.commit()
    audit.update(db, l, 'lesson_update', 'ویرایش درس')
    return lesson_out(db, l)


@router.put('/lessons/{pk}/')
def lessons_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(read_open_write_staff)):
    return _lessons_update(request, pk, body, db, p, False)


@router.patch('/lessons/{pk}/')
def lessons_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal | None = Depends(read_open_write_staff)):
    return _lessons_update(request, pk, body, db, p, True)


@router.delete('/lessons/{pk}/')
def lessons_delete(pk: str, request: Request, db: Session = Depends(get_db),
                   p: Principal | None = Depends(read_open_write_staff)):
    l = _lesson_for_write(db, p, pk)
    audit = _lesson_audit(request)
    audit.before(l)
    db.delete(l)
    db.commit()
    audit.delete('lesson_delete', 'حذف درس')
    return Response(status_code=204)


@router.post('/lessons/{pk}/')
def lessons_not_allowed(pk: str, request: Request, p: Principal | None = Depends(read_open_write_staff)):
    return _not_allowed(request)


# ===========================================================================
# درس‌های مجاز مدرس
# ===========================================================================
@router.get('/my-lessons/')
def my_lessons(db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    teacher = teacher_employee(p)
    if teacher is None:
        return []
    perms = list(db.scalars(select(TeacherLessonPermission).where(TeacherLessonPermission.teacher_id == teacher.id)
                            .order_by(TeacherLessonPermission.teacher_id, TeacherLessonPermission.lesson_id)))
    out = []
    for perm in perms:
        lesson = db.get(Lesson, perm.lesson_id)
        dept = db.get(Department, lesson.department_id)
        count = len(list(db.scalars(select(Question.id).where(Question.lesson_id == lesson.id))))
        out.append({'id': lesson.id, 'name': lesson.name, 'department': dept.name, 'branch': lesson.branch,
                    'question_count': count})
    return out


@router.put('/my-lessons/')
@router.post('/my-lessons/')
@router.patch('/my-lessons/')
@router.delete('/my-lessons/')
def my_lessons_not_allowed(request: Request, p: Principal = Depends(require_staff_or_teacher)):
    return _not_allowed(request)


# ===========================================================================
# بانک سؤال
# ===========================================================================
def question_out(db: Session, q: Question):
    lesson = db.get(Lesson, q.lesson_id)
    return {'id': q.id, 'lesson': q.lesson_id, 'lesson_name': lesson.name if lesson else '', 'text': q.text,
            'options': q.options, 'is_active': bool(q.is_active), 'created_at': iso(q.created_at)}


def _teacher_lesson_ids(db, p):
    """شناسه‌ی درس‌های مجاز مدرس؛ برای غیرمدرس None."""
    teacher = teacher_employee(p)
    if teacher is None:
        return None
    return set(db.scalars(select(TeacherLessonPermission.lesson_id).where(TeacherLessonPermission.teacher_id == teacher.id)))


def _visible_questions(db, p, lesson_filter=''):
    """سؤال‌های قابل‌دیدن: مسئول آموزش فقط شعبه‌ی خودش؛ مدرس فقط درس‌های مجازش."""
    rows = list(db.scalars(select(Question).order_by(Question.created_at.desc(), Question.id.desc())))
    lessons = {l.id: l for l in db.scalars(select(Lesson))}
    scope = officer_scope(db, p)
    if scope is not None:
        rows = [q for q in rows if q.lesson_id in lessons and branch_allowed(scope, lessons[q.lesson_id].branch)]
    allowed = _teacher_lesson_ids(db, p)
    if allowed is not None:
        rows = [q for q in rows if q.lesson_id in allowed]
    if lesson_filter:
        wanted = _int_or_none(lesson_filter)
        rows = [q for q in rows if q.lesson_id == wanted]
    return rows


def _question_or_404(db, p, pk):
    q = _get_or_404(db, Question, pk, 'Question')
    if q not in _visible_questions(db, p):
        raise not_found('Question')
    return q


def _question_audit(request, db):
    lessons = {}

    def branch_of(q):
        lesson = db.get(Lesson, q.lesson_id)
        return lesson.branch if lesson else ''

    return Audit(request, 'class', 'سؤال آزمون', label_func=lambda q: (q.text or '')[:60], branch_func=branch_of,
                 skip=('lesson_id',), fk_text=fk_text)


def _check_options(value):
    if not isinstance(value, list) or not (2 <= len(value) <= 4):
        raise FieldError('تعداد گزینه‌ها باید بین ۲ تا ۴ باشد.')
    correct = 0
    for opt in value:
        if not isinstance(opt, dict) or not str(opt.get('text', '')).strip():
            raise FieldError('متن همه‌ی گزینه‌ها باید پر شده باشد.')
        if opt.get('is_correct'):
            correct += 1
    if correct < 1:
        raise FieldError('باید حداقل یک گزینه به‌عنوان پاسخ صحیح مشخص شود.')
    if correct == len(value):
        raise FieldError('همه‌ی گزینه‌ها نمی‌توانند صحیح باشند.')
    return value


def _validate_question(db, body: Body, partial=False):
    v = Validator(body, partial)
    vfields.pk(v, 'lesson', db, Lesson)
    v.char('text')
    vfields.boolean(v, 'is_active')          # فعال/غیرفعال؛ ارسال‌نشده = بدون تغییر (سؤال تازه: فعال)
    # options: اگر ارسال نشود پیش‌فرض (لیست خالی) است؛ اگر ارسال شود اعتبارسنجی می‌شود
    if 'options' in body.data:
        if body.data['options'] is None:
            v._error('options', 'این مقدار نباید توهی باشد.')
        else:
            try:
                v.out['options'] = _check_options(body.data['options'])
            except FieldError as e:
                v._error('options', str(e))
    elif not partial:
        v.out['options'] = []
    out = v.finish()
    if 'lesson' in out:
        out['lesson_id'] = out.pop('lesson').id
    return out


def _check_lesson_branch(db, p, lesson_id):
    """مدرس مستقیم در بانک نمی‌نویسد؛ مسئول آموزش فقط برای درس‌های شعبه‌ی خودش."""
    if _teacher_lesson_ids(db, p) is not None:
        raise forbidden('سؤال‌ها را از «ارسال سؤالات برای مدیر» بفرستید؛ پس از تأیید مدیر وارد بانک می‌شوند.')
    scope = officer_scope(db, p)
    if scope is not None and lesson_id is not None:
        lesson = db.get(Lesson, lesson_id)
        if lesson is not None and not branch_allowed(scope, lesson.branch):
            raise forbidden('شما فقط برای درس‌های شعبه‌ی خودتان می‌توانید سؤال ثبت کنید.')


@router.get('/questions/')
def questions_list(lesson: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    return [question_out(db, q) for q in _visible_questions(db, p, lesson)]


@router.post('/questions/')
def questions_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                     p: Principal = Depends(require_staff_or_teacher)):
    data = _validate_question(db, body)
    _check_lesson_branch(db, p, data.get('lesson_id'))
    q = Question(**data)
    db.add(q)
    db.commit()
    _question_audit(request, db).create(q, 'question_create', 'افزودن سؤال آزمون')
    return JSONResponse(question_out(db, q), status_code=201)


BULK_MAX = 500


@router.post('/questions/bulk/')
def questions_bulk(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_staff_or_teacher)):
    """ایمپورت دسته‌ای از اکسل: همه‌یا‌هیچ."""
    if _teacher_lesson_ids(db, p) is not None:
        raise forbidden('ایمپورت بانک سوالات فقط برای مدیر/مسئول آموزش است.')
    lesson = None
    lesson_id = _int_or_none(body.get('lesson')) if not isinstance(body.get('lesson'), bool) else None
    if lesson_id is not None and abs(lesson_id) <= 2147483647:
        lesson = db.get(Lesson, lesson_id)
    if lesson is None:
        return JSONResponse({'detail': 'درس معتبر نیست.'}, status_code=400)
    if not branch_allowed(officer_scope(db, p), lesson.branch):
        raise forbidden('شما فقط برای درس‌های شعبه‌ی خودتان می‌توانید سؤال ثبت کنید.')
    items = body.get('questions')
    if not isinstance(items, list) or not items:
        return JSONResponse({'detail': 'هیچ سؤالی ارسال نشده است.'}, status_code=400)
    if len(items) > BULK_MAX:
        return JSONResponse({'detail': f'در هر ایمپورت حداکثر {BULK_MAX} سؤال مجاز است.'}, status_code=400)
    cleaned, errors = [], []
    seen = set(db.scalars(select(Question.text).where(Question.lesson_id == lesson.id)))
    for i, it in enumerate(items, 1):
        try:
            if not isinstance(it, dict):
                raise FieldError('ساختار سؤال معتبر نیست.')
            text = str(it.get('text', ''))
            if not text or not text.strip():
                raise FieldError('متن سؤال نمی‌تواند خالی باشد.')
            text = text.strip()
            opts = _check_options(it.get('options'))
            if sum(1 for o in opts if o.get('is_correct')) != 1:
                raise FieldError('دقیقاً یک گزینه باید صحیح باشد.')
            if text in seen:
                raise FieldError('این سؤال تکراری است.')
            seen.add(text)
            cleaned.append({'text': text, 'options': [
                {'text': str(o['text']).strip(), 'is_correct': bool(o.get('is_correct'))} for o in opts]})
        except FieldError as e:
            errors.append(f'سؤال {i}: {e}')
    if errors:
        return JSONResponse({'detail': 'برخی سؤال‌ها معتبر نیستند؛ چیزی ثبت نشد.', 'errors': errors[:50]},
                            status_code=400)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    for c in cleaned:
        db.add(Question(lesson_id=lesson.id, text=c['text'], options=c['options'], created_at=now))
    db.commit()
    audit_mod.record(request, 'class', 'question_bulk_import',
                     f'ایمپورت اکسل: افزودن {len(cleaned)} سؤال به بانک درس «{lesson.name}»',
                     target_type='سؤال آزمون', target_id=str(lesson.id), target_label=lesson.name, branch=lesson.branch)
    return JSONResponse({'created': len(cleaned)}, status_code=201)


@router.get('/questions/{pk}/')
def questions_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    return question_out(db, _question_or_404(db, p, pk))


def _questions_update(request, pk, body, db, p, partial):
    q = _question_or_404(db, p, pk)
    audit = _question_audit(request, db)
    audit.before(q)
    data = _validate_question(db, body, partial=partial)
    if 'options' not in body.data:
        data.pop('options', None)          # در ویرایش، گزینه‌ی ارسال‌نشده دست‌نخورده می‌ماند
    _check_lesson_branch(db, p, data.get('lesson_id'))
    for key, value in data.items():
        setattr(q, key, value)
    db.commit()
    audit.update(db, q, 'question_update', 'ویرایش سؤال آزمون')
    return question_out(db, q)


@router.put('/questions/{pk}/')
def questions_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal = Depends(require_staff_or_teacher)):
    return _questions_update(request, pk, body, db, p, False)


@router.patch('/questions/{pk}/')
def questions_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal = Depends(require_staff_or_teacher)):
    return _questions_update(request, pk, body, db, p, True)


@router.delete('/questions/{pk}/')
def questions_delete(pk: str, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require_staff_or_teacher)):
    q = _question_or_404(db, p, pk)
    audit = _question_audit(request, db)
    audit.before(q)
    if _teacher_lesson_ids(db, p) is not None:
        raise forbidden('حذف سؤال بانک فقط برای مدیر/مسئول آموزش است.')
    db.delete(q)
    db.commit()
    audit.delete('question_delete', 'حذف سؤال آزمون')
    return Response(status_code=204)


@router.post('/questions/{pk}/')
def questions_not_allowed(pk: str, request: Request, p: Principal = Depends(require_staff_or_teacher)):
    return _not_allowed(request)


# ===========================================================================
# سؤالات درخواستیِ مدرس
# ===========================================================================
def _jalali_of(dt):
    try:
        j = gregorian_to_jalali(dt.year, dt.month, dt.day)
        return f'{j[0]}/{j[1]:02d}/{j[2]:02d}'
    except Exception:
        return ''


def submission_out(db: Session, s: QuestionSubmission):
    teacher = db.get(Employee, s.teacher_id)
    lesson = db.get(Lesson, s.lesson_id)
    dept = db.get(Department, lesson.department_id) if lesson else None
    return {'id': s.id, 'teacher': s.teacher_id, 'teacher_name': teacher.name if teacher else '',
            'lesson': s.lesson_id, 'lesson_name': lesson.name if lesson else '',
            'department_name': dept.name if dept else '', 'branch': lesson.branch if lesson else '',
            'questions': s.questions, 'count': len(s.questions or []), 'status': s.status,
            'approved_count': s.approved_count, 'note': s.note, 'reviewed_by': s.reviewed_by,
            'reviewed_at': iso(s.reviewed_at) if s.reviewed_at else None, 'created_at': iso(s.created_at),
            'created_jalali': _jalali_of(s.created_at)}


def _visible_submissions(db, p, status=''):
    rows = list(db.scalars(select(QuestionSubmission).order_by(QuestionSubmission.created_at.desc(),
                                                               QuestionSubmission.id.desc())))
    lessons = {l.id: l for l in db.scalars(select(Lesson))}
    scope = officer_scope(db, p)
    if scope is not None:
        rows = [s for s in rows if s.lesson_id in lessons and branch_allowed(scope, lessons[s.lesson_id].branch)]
    teacher = teacher_employee(p)
    if teacher is not None:
        rows = [s for s in rows if s.teacher_id == teacher.id]
    if status:
        rows = [s for s in rows if s.status == status]
    return rows


def _submission_or_404(db, p, pk, status=''):
    s = _get_or_404(db, QuestionSubmission, pk, 'QuestionSubmission')
    if s not in _visible_submissions(db, p, status):
        raise not_found('QuestionSubmission')
    return s


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _check_items(items, max_items=30, minimum=10):
    """اعتبارسنجی لیست سؤال‌های یک دسته (validate_question_items)؛ لیست پاک‌شده یا FieldError."""
    if not isinstance(items, list) or not items:
        raise FieldError('حداقل یک سؤال لازم است.')
    if len(items) < minimum:
        raise FieldError(f'برای ارسال حداقل {minimum} سؤال لازم است (فعلاً {len(items)} سؤال).')
    if len(items) > max_items:
        raise FieldError(f'در هر ارسال حداکثر {max_items} سؤال مجاز است.')
    cleaned = []
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise FieldError(f'سؤال {i} معتبر نیست.')
        try:
            text = str(it.get('text', ''))
            if not text or not text.strip():
                raise FieldError('متن سؤال نمی‌تواند خالی باشد.')
            opts = _check_options(it.get('options'))
        except FieldError as e:
            raise FieldError(f'سؤال {i}: {e}')
        if sum(1 for o in opts if o.get('is_correct')) != 1:
            raise FieldError(f'سؤال {i}: دقیقاً یک گزینه باید صحیح باشد.')
        cleaned.append({'text': text.strip(), 'options': [
            {'text': str(o['text']).strip(), 'is_correct': bool(o.get('is_correct'))} for o in opts]})
    return cleaned


@router.get('/question-submissions/')
def submissions_list(status: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    return [submission_out(db, s) for s in _visible_submissions(db, p, status)]


@router.post('/question-submissions/')
def submissions_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal = Depends(require_staff_or_teacher)):
    teacher = teacher_employee(p)
    if teacher is None:
        raise forbidden('فقط مدرس می‌تواند سؤال درخواست کند.')
    lesson = None
    raw = body.get('lesson')
    try:
        if isinstance(raw, bool) or raw is None:
            raise TypeError
        lesson_id = int(raw)
        lesson = db.get(Lesson, lesson_id) if abs(lesson_id) <= 2147483647 else None
    except (TypeError, ValueError):
        lesson = None
    if lesson is None:
        return JSONResponse({'detail': 'درس معتبر نیست.'}, status_code=400)
    if db.scalars(select(TeacherLessonPermission.id).where(TeacherLessonPermission.teacher_id == teacher.id,
                                                           TeacherLessonPermission.lesson_id == lesson.id)).first() is None:
        raise forbidden('برای این درس مجوز درج سؤال ندارید.')
    try:
        items = _check_items(body.get('questions'))
    except FieldError as e:
        return JSONResponse({'detail': str(e)}, status_code=400)
    sub = QuestionSubmission(teacher_id=teacher.id, lesson_id=lesson.id, questions=items)
    db.add(sub)
    db.commit()
    audit_mod.record(request, 'class', 'question_submission_create',
                     f'ارسال {len(items)} سؤال برای درس «{lesson.name}» توسط {teacher.name}',
                     target_type='سؤالات درخواست‌شده', target_id=str(sub.id), target_label=lesson.name,
                     branch=lesson.branch)
    return JSONResponse(submission_out(db, sub), status_code=201)


@router.get('/question-submissions/{pk}/')
def submissions_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    return submission_out(db, _submission_or_404(db, p, pk))


@router.patch('/question-submissions/{pk}/')
def submissions_patch(pk: str, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal = Depends(require_staff_or_teacher)):
    s = _submission_or_404(db, p, pk)
    # مدرس دسته‌ی تأییدشده را نمی‌تواند ویرایش کند (سؤال‌هایش وارد بانک شده‌اند)
    if teacher_employee(p) is not None and s.status == 'approved':
        raise forbidden('دسته‌ی تأییدشده قابل ویرایش نیست؛ سؤال‌هایش وارد بانک شده‌اند.')
    v = Validator(body, True)
    vfields.pk(v, 'lesson', db, Lesson)
    if 'questions' in body.data:
        if body.data['questions'] is None:
            v._error('questions', 'این مقدار نباید توهی باشد.')
        else:
            v.out['questions'] = body.data['questions']
    data = v.finish()
    if 'lesson' in data:
        s.lesson_id = data['lesson'].id
    if 'questions' in data:
        s.questions = data['questions']
    db.commit()
    return submission_out(db, s)


@router.delete('/question-submissions/{pk}/')
def submissions_delete(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff_or_teacher)):
    s = _submission_or_404(db, p, pk)
    if teacher_employee(p) is not None and s.status == 'approved':
        raise forbidden('دسته‌ی تأییدشده قابل حذف نیست؛ سؤال‌هایش وارد بانک شده‌اند.')
    db.delete(s)
    db.commit()
    return Response(status_code=204)


def _staff_only(p):
    if staff_role(p) is None:
        raise forbidden('فقط مدیر/مسئول آموزش می‌تواند سؤال‌ها را بررسی کند.')


@router.post('/question-submissions/{pk}/approve/')
def submissions_approve(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                        p: Principal = Depends(require_staff_or_teacher)):
    _staff_only(p)
    sub = _submission_or_404(db, p, pk)
    if sub.status != 'pending':
        return JSONResponse({'detail': 'این دسته قبلاً بررسی شده است.'}, status_code=400)
    exclude = body.get('exclude', [])
    if not isinstance(exclude, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in exclude):
        return JSONResponse({'detail': 'فهرست سؤال‌های کنارگذاشته معتبر نیست.'}, status_code=400)
    skip = set(exclude)
    keep = [q for i, q in enumerate(sub.questions) if i not in skip]
    if not keep:
        return JSONResponse({'detail': 'حداقل یک سؤال باید تأیید شود؛ برای رد کردن همه از «رد دسته» استفاده کنید.'},
                            status_code=400)
    lesson = db.get(Lesson, sub.lesson_id)
    teacher = db.get(Employee, sub.teacher_id)
    now = _now()
    for q in keep:
        db.add(Question(lesson_id=sub.lesson_id, text=q['text'], options=q['options'], created_at=now))
    sub.status = 'approved'
    sub.approved_count = len(keep)
    sub.reviewed_by = audit_mod.actor_info(p)[0]
    sub.reviewed_at = now
    db.commit()
    audit_mod.record(request, 'class', 'question_submission_approve',
                     f'تأیید {len(keep)} سؤال درخواستیِ {teacher.name} برای درس «{lesson.name}»',
                     target_type='سؤالات درخواست‌شده', target_id=str(sub.id), target_label=lesson.name,
                     branch=lesson.branch)
    return submission_out(db, sub)


@router.post('/question-submissions/{pk}/reject/')
def submissions_reject(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal = Depends(require_staff_or_teacher)):
    _staff_only(p)
    sub = _submission_or_404(db, p, pk)
    if sub.status != 'pending':
        return JSONResponse({'detail': 'این دسته قبلاً بررسی شده است.'}, status_code=400)
    lesson = db.get(Lesson, sub.lesson_id)
    teacher = db.get(Employee, sub.teacher_id)
    sub.status = 'rejected'
    sub.note = str(body.get('note', '')).strip()[:500]
    sub.reviewed_by = audit_mod.actor_info(p)[0]
    sub.reviewed_at = _now()
    db.commit()
    audit_mod.record(request, 'class', 'question_submission_reject',
                     f'رد دسته‌ی سؤالات {teacher.name} برای درس «{lesson.name}»',
                     target_type='سؤالات درخواست‌شده', target_id=str(sub.id), target_label=lesson.name,
                     branch=lesson.branch)
    return submission_out(db, sub)


@router.put('/question-submissions/{pk}/')
@router.post('/question-submissions/{pk}/')
def submissions_not_allowed(pk: str, request: Request, p: Principal = Depends(require_staff_or_teacher)):
    return _not_allowed(request)


# ===========================================================================
# دپارتمان‌های فعال در شعبه
# ===========================================================================
def branch_department_out(db: Session, b: BranchDepartment):
    dept = db.get(Department, b.department_id)
    return {'id': b.id, 'branch': b.branch, 'department': b.department_id,
            'department_name': dept.name if dept else ''}


def _bd_audit(request, db):
    def label(b):
        dept = db.get(Department, b.department_id)
        return f'{dept.name if dept else ""} — {b.branch}'

    return Audit(request, 'class', 'دپارتمان شعبه', label_func=label, skip=('department_id',), fk_text=fk_text)


def _validate_branch_department(db, body: Body, instance=None, partial=False):
    v = Validator(body, partial)
    v.char('branch', max_length=100)
    vfields.pk(v, 'department', db, Department)
    out = v.finish()
    branch = out.get('branch', instance.branch if instance else None)
    dept = out.get('department')
    dept_id = dept.id if dept is not None else (instance.department_id if instance else None)
    if branch is not None and dept_id is not None and ('branch' in out or 'department' in out):
        q = select(BranchDepartment.id).where(BranchDepartment.branch == branch, BranchDepartment.department_id == dept_id)
        if instance is not None:
            q = q.where(BranchDepartment.id != instance.id)
        if db.scalars(q).first() is not None:
            raise ApiError({'non_field_errors': ['فیلدهای branch, department باید یک مجموعه یکتا باشند.']}, 400)
    if 'department' in out:
        out['department_id'] = out.pop('department').id
    return out


@router.get('/branch-departments/')
def branch_departments_list(branch: str = '', db: Session = Depends(get_db)):
    q = select(BranchDepartment).order_by(BranchDepartment.id)
    if branch:
        # جنگو با فیلتر شعبه از ایندکس (شعبه، دپارتمان) می‌خواند؛ پس ترتیب بر پایه‌ی دپارتمان است
        q = select(BranchDepartment).where(BranchDepartment.branch == branch).order_by(BranchDepartment.department_id)
    return [branch_department_out(db, b) for b in db.scalars(q)]


@router.post('/branch-departments/')
def branch_departments_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                              p: Principal | None = Depends(read_open_write_staff)):
    data = _validate_branch_department(db, body)
    _officer_check_branch(db, p, data.get('branch'))
    b = BranchDepartment(**data)
    db.add(b)
    db.commit()
    _bd_audit(request, db).create(b, 'branch_department_create', 'فعال‌کردن دپارتمان برای شعبه')
    return JSONResponse(branch_department_out(db, b), status_code=201)


@router.get('/branch-departments/{pk}/')
def branch_departments_get(pk: str, db: Session = Depends(get_db)):
    return branch_department_out(db, _get_or_404(db, BranchDepartment, pk, 'BranchDepartment'))


@router.patch('/branch-departments/{pk}/')
def branch_departments_patch(pk: str, body: Body = Depends(read_body), db: Session = Depends(get_db),
                             p: Principal | None = Depends(read_open_write_staff)):
    b = _get_or_404(db, BranchDepartment, pk, 'BranchDepartment')
    _officer_check_branch(db, p, b.branch)
    data = _validate_branch_department(db, body, instance=b, partial=True)
    if 'branch' in data:
        _officer_check_branch(db, p, data['branch'])
    for key, value in data.items():
        setattr(b, key, value)
    db.commit()
    return branch_department_out(db, b)


@router.delete('/branch-departments/{pk}/')
def branch_departments_delete(pk: str, request: Request, db: Session = Depends(get_db),
                              p: Principal | None = Depends(read_open_write_staff)):
    b = _get_or_404(db, BranchDepartment, pk, 'BranchDepartment')
    _officer_check_branch(db, p, b.branch)
    audit = _bd_audit(request, db)
    audit.before(b)
    db.delete(b)
    db.commit()
    audit.delete('branch_department_delete', 'غیرفعال‌کردن دپارتمان برای شعبه')
    return Response(status_code=204)


@router.put('/branch-departments/{pk}/')
@router.post('/branch-departments/{pk}/')
def branch_departments_not_allowed(pk: str, request: Request,
                                   p: Principal | None = Depends(read_open_write_manager)):
    return _not_allowed(request)


# ===========================================================================
# مجوز درج سؤال مدرس
# ===========================================================================
def _perm_teacher(db, p, teacher_id):
    """مدرس را برمی‌گرداند یا (None, پاسخ خطا)."""
    teacher = None
    try:
        key = int(teacher_id)
        if abs(key) <= 2147483647:
            teacher = db.scalars(select(Employee).where(Employee.id == key, Employee.role == 'مدرس')).first()
    except (TypeError, ValueError):
        pass
    if teacher is None:
        return None, JSONResponse({'detail': 'مدرس پیدا نشد.'}, status_code=404)
    if staff_role(p) == ROLE_OFFICER:
        if not branch_allowed(officer_scope(db, p), teacher.branch):
            return None, JSONResponse({'detail': 'شما فقط به مدرسین شعبه‌ی خودتان دسترسی دارید.'}, status_code=403)
    return teacher, None


def _perm_payload(db, teacher):
    ids = list(db.scalars(select(TeacherLessonPermission.lesson_id).where(TeacherLessonPermission.teacher_id == teacher.id)))
    return {'teacher': teacher.id, 'lesson_ids': sorted(ids)}


@router.get('/teacher-permissions/')
def teacher_permissions_get(teacher: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    t, error = _perm_teacher(db, p, teacher)
    if error:
        return error
    return _perm_payload(db, t)


@router.post('/teacher-permissions/')
def teacher_permissions_post(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                             p: Principal = Depends(require_staff)):
    teacher, error = _perm_teacher(db, p, body.get('teacher'))
    if error:
        return error

    def id_list(key):
        value = body.get(key, [])
        if not isinstance(value, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in value):
            raise ValueError(key)
        return set(value)

    try:
        enable, disable = id_list('enable'), id_list('disable')
    except ValueError:
        return JSONResponse({'detail': 'فهرست درس‌ها معتبر نیست.'}, status_code=400)
    if enable & disable:
        return JSONResponse({'detail': 'یک درس نمی‌تواند هم‌زمان فعال و غیرفعال شود.'}, status_code=400)

    sort_key = _lesson_sort_key(db)
    lessons = {l.id: l for l in db.scalars(select(Lesson).where(Lesson.id.in_(enable or [0])))}
    if set(lessons) != enable:
        return JSONResponse({'detail': 'یکی از درس‌ها پیدا نشد.'}, status_code=400)
    teacher_branch = branch_key(db, teacher.branch)
    for lesson in sorted(lessons.values(), key=sort_key):
        if branch_key(db, lesson.branch) != teacher_branch:
            return JSONResponse({'detail': f'درس «{lesson.name}» متعلق به شعبه‌ی این مدرس نیست.'}, status_code=400)

    before_ids = set(db.scalars(select(TeacherLessonPermission.lesson_id).where(
        TeacherLessonPermission.teacher_id == teacher.id)))
    for lesson_id in enable:
        if lesson_id not in before_ids:
            db.add(TeacherLessonPermission(teacher_id=teacher.id, lesson_id=lesson_id))
    if disable:
        db.execute(delete(TeacherLessonPermission).where(TeacherLessonPermission.teacher_id == teacher.id,
                                                         TeacherLessonPermission.lesson_id.in_(disable)))
    db.commit()
    turned_on = sorted((l for l_id, l in lessons.items() if l_id not in before_ids), key=sort_key)
    off_ids = disable & before_ids
    turned_off = sorted(db.scalars(select(Lesson).where(Lesson.id.in_(off_ids or [0]))), key=sort_key)
    changes = [{'field': l.name, 'old': 'غیرفعال', 'new': 'فعال'} for l in turned_on] + \
              [{'field': l.name, 'old': 'فعال', 'new': 'غیرفعال'} for l in turned_off]
    if changes:
        audit_mod.record(request, 'teacher', 'teacher_permission_update', f'ویرایش مجوزهای تدریس مدرس: {teacher.name}',
                         target_type='مدرس', target_id=str(teacher.id), target_label=teacher.name,
                         branch=teacher.branch, changes=changes)
    return _perm_payload(db, teacher)


@router.put('/teacher-permissions/')
@router.patch('/teacher-permissions/')
@router.delete('/teacher-permissions/')
def teacher_permissions_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)
