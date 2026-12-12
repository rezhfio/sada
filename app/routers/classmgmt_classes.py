# -*- coding: utf-8 -*-
"""
مدیریت کلاس‌ها - کلاس‌ها، ثبت‌نام و نتیجه‌ی دانش‌پژوه (همان بخش دیگری از class_management/views.py جنگو):

  /api/classmgmt/classes/                    کلاس‌ها (+ students و enroll)
  /api/classmgmt/enrollments/                ثبت‌نام‌ها: مشاهده، ثبت نمره/غیبت (PATCH)، حذف
  /api/classmgmt/enrollment-limits/          سقف دفعات ثبت‌نام هر دوره (مدیر کل)
"""
import datetime
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import notify, section_access, term_access, throttle, vfields
from ..auth import Principal, current_principal
from ..ban_utils import auto_ban_days, jalali_str, today
from ..class_common import fk_text, public_registration_enabled, site_settings
from ..common import ApiError, Audit, detail_error, Body, Validator, forbidden, iso, not_found, read_body
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..enroll_snapshot import duration_hours_raw, fill_snapshot
from ..member_profile import INCOMPLETE_INFO_MESSAGE, member_missing_fields
from ..models import (
    AcademicTerm, Branch, Class, Department, Employee, Enrollment, Lesson, Member, MemberBan, PlacementAttempt,
    Seminar, SeminarEnrollment, TermEnrollmentLimit, User, class_management_class_prerequisites as ClassPrereq,
)
from ..permissions import (
    FORBIDDEN, NOT_AUTH, canonical_branch_name, member_of, officer_branch_name, read_open_write_staff,
    require_manager, require_staff, same_branch, staff_role, teacher_employee,
)
from ..sections import can, require_perm
from ..utils import jalali_age, parse_jalali_date, to_english_digits, to_persian_digits

router = APIRouter(prefix='/api/classmgmt')

CLASS_TYPES = ('حضوری', 'مجازی')
GENDERS = ('مردانه', 'زنانه', 'مختلط')
OFFICER_ONLY_OWN_BRANCH = 'شما فقط در شعبه‌ی خودتان می‌توانید ثبت یا ویرایش کنید.'
_TRUE_WORDS = ('1', 'true', 'yes')


def _not_allowed(request: Request):
    return JSONResponse({'detail': f'متد {request.method} مجاز نیست.'}, status_code=405)


def _get_or_404(db: Session, model, pk, name):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    obj = db.get(model, key) if abs(key) <= 2147483647 else None
    if obj is None:
        raise not_found(name)
    return obj


def _int_or_zero(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


# ===========================================================================
# خروجی کلاس
# ===========================================================================
class ClassLookups:
    """داده‌های جانبی کلاس‌ها (درس، دپارتمان، مدرس، دوره، شعبه، پیش‌نیاز، تعداد ثبت‌نام) یک‌جا و یک‌بار بار می‌شوند."""

    def __init__(self, db: Session):
        self.lessons = {l.id: l for l in db.scalars(select(Lesson))}
        self.depts = {d.id: d for d in db.scalars(select(Department))}
        self.employees = {e.id: e for e in db.scalars(select(Employee))}
        self.terms = {t.id: t for t in db.scalars(select(AcademicTerm))}
        self.provinces = {b.name: b.province for b in db.scalars(select(Branch))}
        self.prereq = {}
        for row in db.execute(select(ClassPrereq.class_id, ClassPrereq.lesson_id)):
            self.prereq.setdefault(row[0], []).append(row[1])
        self.counts = dict(db.execute(select(Enrollment.class_obj_id, func.count(Enrollment.id))
                                      .where(Enrollment.class_obj_id.is_not(None)).group_by(Enrollment.class_obj_id)).all())


def class_out(lk: ClassLookups, c: Class, partial=False):
    lesson = lk.lessons.get(c.lesson_id) if c.lesson_id else None
    dept = lk.depts.get(c.department_id)
    teacher = lk.employees.get(c.teacher_id) if c.teacher_id else None
    term = lk.terms.get(c.term_id) if c.term_id else None
    pre_lessons = sorted((lk.lessons[i] for i in lk.prereq.get(c.id, []) if i in lk.lessons), key=lambda l: l.id)
    names = [l.name for l in pre_lessons]
    enrolled = lk.counts.get(c.id, 0)
    out = {
        'id': c.id, 'name': c.name, 'lesson': c.lesson_id, 'class_type': c.class_type, 'is_national': c.is_national,
        'is_special': c.is_special, 'department': c.department_id, 'department_name': dept.name if dept else '',
        'branch': c.branch, 'branch_province': lk.provinces.get(c.branch), 'teacher': c.teacher_id,
        'teacher_name': teacher.name if teacher else None, 'term': c.term_id,
        'term_order': term.order if term else None, 'term_year': term.year if term else None,
        'capacity': c.capacity, 'duration_hours_raw': duration_hours_raw(c), 'start_date': c.start_date, 'day': c.day,
        'start_time': c.start_time, 'entry_time': c.entry_time, 'gender': c.gender,
        'prerequisites': [l.id for l in pre_lessons], 'prerequisite_mode': c.prerequisite_mode,
        'prerequisite_names': names, 'prerequisite': pre_lessons[0].id if pre_lessons else None,
        'prerequisite_name': '، '.join(names) if names else None, 'is_published': c.is_published,
        'has_online_exam': c.has_online_exam, 'age_limit_enabled': c.age_limit_enabled, 'min_age': c.min_age,
        'max_age': c.max_age, 'enrolled_count': enrolled, 'is_full': enrolled >= c.capacity,
        'created_at': iso(c.created_at),
    }
    if lesson is not None:
        out['lesson_name'] = lesson.name       # (DRF: وقتی درس نیست این کلید اصلاً نمی‌آید)
    if partial and term is None:
        # DRF: در پاسخِ PATCH مقدار پیش‌فرضِ فیلدهای فقط‌خواندنی حذف می‌شود
        del out['term_order'], out['term_year']
    return out


def _class_audit(request):
    return Audit(request, 'class', 'کلاس', skip=('lesson_id', 'department_id', 'term_id', 'teacher_id'), fk_text=fk_text)


# ===========================================================================
# اعتبارسنجی کلاس
# ===========================================================================
def _validate_class(db: Session, body: Body, instance: Class | None = None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=200)
    vfields.pk(v, 'lesson', db, Lesson, required=False, allow_null=True)
    vfields.choice(v, 'class_type', CLASS_TYPES, default='حضوری')
    vfields.boolean(v, 'is_national', default=False)
    vfields.boolean(v, 'is_special', default=False)
    vfields.pk(v, 'department', db, Department)
    v.char('branch', required=False, allow_blank=True, max_length=100, default='')
    vfields.pk(v, 'teacher', db, Employee, required=False, allow_null=True)
    vfields.pk(v, 'term', db, AcademicTerm, required=False, allow_null=True)
    vfields.integer(v, 'capacity', minimum=0, required=True)
    v.char('start_date', required=False, allow_blank=True, max_length=20, default='')
    v.char('day', required=False, allow_blank=True, max_length=50, default='')
    v.char('start_time', required=False, allow_blank=True, max_length=10, default='')
    v.char('entry_time', required=False, allow_blank=True, max_length=10, default='')
    vfields.choice(v, 'gender', GENDERS, default='مختلط')
    vfields.pk_list(v, 'prerequisites', db, Lesson)
    vfields.choice(v, 'prerequisite_mode', ('all', 'any'), default='all')
    vfields.boolean(v, 'is_published', default=False)
    vfields.boolean(v, 'has_online_exam', default=False)
    vfields.boolean(v, 'age_limit_enabled', default=False)
    vfields.integer(v, 'min_age', minimum=0, maximum=32767, allow_null=True)
    vfields.integer(v, 'max_age', minimum=0, maximum=32767, allow_null=True)
    out = v.finish()
    if instance is not None:
        out = {k: x for k, x in out.items() if k in body.data}      # مقدار پیش‌فرض فقط هنگام ساخت
    _validate_class_rules(db, out, instance)
    # آبجکت‌ها ← شناسه (برای ذخیره)
    for key in ('lesson', 'department', 'teacher', 'term'):
        if key in out:
            obj = out.pop(key)
            out[f'{key}_id'] = obj.id if obj is not None else None
    return out


def _validate_class_rules(db: Session, attrs, instance: Class | None):
    """قواعد ClassSerializer.validate: نوع درس، فعال‌بودن دوره برای شعبه، رده‌ی سنی."""
    if 'lesson' in attrs:
        lesson = attrs['lesson']
        is_national = attrs.get('is_national', instance.is_national if instance else False)
        if lesson is not None:
            if is_national and lesson.class_type != 'مجازی':
                raise ApiError({'lesson': ['کلاس مجازیِ ملی باید از درسِ بخش «دوره‌های مجازی ملی» استفاده کند.']}, 400)
            if not is_national and lesson.class_type != 'حضوری':
                raise ApiError({'lesson': ['این درس مخصوصِ «دوره‌های مجازی ملی» است؛ برای کلاس حضوری/استانی قابل‌استفاده نیست.']}, 400)

    term = attrs.get('term')
    if term is not None and (instance is None or instance.term_id != term.id):
        branch = attrs['branch'] if 'branch' in attrs else (instance.branch if instance else '')
        national = attrs.get('is_national', instance.is_national if instance else False)
        if not term_access.is_term_active(db, term, '' if national else branch):
            raise ApiError({'term': [f'«دوره {term.order:02d} سال {term.year}» برای این شعبه فعال نیست؛ مدیر کل باید در «تنظیمات دوره ← دسترسی به دوره‌ها» آن را فعال کند.']}, 400)

    if not any(k in attrs for k in ('age_limit_enabled', 'min_age', 'max_age')):
        return
    enabled = attrs.get('age_limit_enabled', instance.age_limit_enabled if instance else False)
    min_age = attrs.get('min_age', instance.min_age if instance else None)
    max_age = attrs.get('max_age', instance.max_age if instance else None)
    if not enabled:
        attrs['age_limit_enabled'] = False
        attrs['min_age'] = None
        attrs['max_age'] = None
        return
    if min_age is None or max_age is None:
        raise ApiError({'min_age': ['برای رده سنی، حداقل و حداکثر سن را وارد کنید.']}, 400)
    if not (0 <= min_age <= 100 and 0 <= max_age <= 100):
        raise ApiError({'min_age': ['سن باید عددی بین ۰ تا ۱۰۰ باشد.']}, 400)
    if min_age > max_age:
        raise ApiError({'min_age': ['حداقل سن نباید از حداکثر سن بیشتر باشد.']}, 400)


def _officer_check_branch(db, p, branch):
    if not branch_allowed(officer_scope(db, p), branch):
        raise forbidden(OFFICER_ONLY_OWN_BRANCH)


def _class_for_write(db, p, pk):
    """مسئول آموزش فقط کلاس‌های شعبه‌ی خودش را می‌بیند (وگرنه ۴۰۴)."""
    c = _get_or_404(db, Class, pk, 'Class')
    if not branch_allowed(officer_scope(db, p), c.branch):
        raise not_found('Class')
    return c


# گزینه‌هایی که مدیر کل می‌تواند جداگانه برای مسئول آموزش ببندد: (دسترسی، فیلد، مقدارِ «خاموش»)
_OPTION_PERMS = (
    ('edu.classes.age', ('age_limit_enabled', 'min_age', 'max_age'), (False, None, None)),
    ('edu.classes.exam', ('has_online_exam',), (False,)),
    ('edu.classes.special', ('is_special',), (False,)),
    ('edu.classes.national', ('is_national',), (False,)),
    ('edu.classes.virtual', ('class_type',), ('حضوری',)),
)
# فیلدهایی که فقط «تغییرشان در ویرایش» جداگانه قابل بستن است
_EDIT_PERMS = {
    'teacher_id': 'edu.classes.edit.teacher', 'capacity': 'edu.classes.edit.capacity',
    'day': 'edu.classes.edit.schedule', 'start_time': 'edu.classes.edit.schedule',
    'entry_time': 'edu.classes.edit.schedule', 'gender': 'edu.classes.edit.gender',
}


def _comparable(value):
    return to_english_digits(value).strip() if isinstance(value, str) else value


def check_option_perms(p, data, instance=None):
    """رده‌ی سنی، آزمون آنلاین، دوره‌ی ویژه، ملی و مجازی (مشترک بین کلاس و سمینار)."""
    for perm, fields, off in _OPTION_PERMS:
        for field, default in zip(fields, off):
            if field not in data:
                continue
            current = getattr(instance, field, default) if instance is not None else default
            if data[field] != current:
                require_perm(p, perm)


def _check_class_update_perms(db, p, c: Class, data, prereqs):
    """هر تغییر باید دسترسی خودش را داشته باشد؛ مقدارِ بدون تغییر آزاد است."""
    changed = {k for k, value in data.items() if _comparable(value) != _comparable(getattr(c, k))}
    if prereqs is not None:
        old = set(db.scalars(select(ClassPrereq.lesson_id).where(ClassPrereq.class_id == c.id)))
        if old != {l.id for l in prereqs}:
            changed.add('prerequisites')
    if 'prerequisites' in changed or 'prerequisite_mode' in changed:
        require_perm(p, 'edu.classes.prereq')
    if 'is_published' in changed:
        require_perm(p, 'edu.classes.publish')
    option_fields = {f for _, fields, _off in _OPTION_PERMS for f in fields}
    check_option_perms(p, data, c)
    others = changed - option_fields - {'prerequisites', 'prerequisite_mode', 'is_published'}
    if others:
        require_perm(p, 'edu.classes.edit')
    for field in sorted(others):
        if field in _EDIT_PERMS:
            require_perm(p, _EDIT_PERMS[field])


def _set_prerequisites(db, c: Class, lessons):
    existing = {r.lesson_id: r for r in db.scalars(select(ClassPrereq).where(ClassPrereq.class_id == c.id))}
    wanted = {l.id for l in lessons}
    for lid, row in existing.items():
        if lid not in wanted:
            db.delete(row)
    for l in lessons:
        if l.id not in existing:
            db.add(ClassPrereq(class_id=c.id, lesson_id=l.id))


# ===========================================================================
# کلاس‌های ترم قبل (عمومی): وقتی ثبت‌نام بسته است و مدیر برای شعبه گزینه‌ی «مشاهده‌ی کلاس‌های ترم قبل» را روشن کرده
# ===========================================================================
@router.get('/prev-classes/')
def prev_classes(request: Request, db: Session = Depends(get_db)):
    """
    {enabled, term, classes}: enabled فقط وقتی True است که ثبت‌نام بسته باشد و برای (شعبه، دوره‌ی جاری) این گزینه روشن باشد.
    بدون پارامتر department، فقط enabled برگردانده می‌شود (برای نمایش یا عدم نمایش دکمه).
    کلاس‌ها: منتشرشده‌های همان دوره، همان شعبه و (در صورت ارسال) همان دپارتمان.
    """
    from ..permissions import canonical_branch_name
    q = request.query_params
    off = {'enabled': False, 'term': None, 'classes': []}
    branch = canonical_branch_name(db, q.get('branch', '') or '')
    if not branch or public_registration_enabled(db):
        return off
    term = term_access.current_term(term_access.all_terms(db))
    if term is None or not section_access.flags(db, term.id, branch)['prev_classes']:
        return off
    out = {'enabled': True, 'term': {'id': term.id, 'year': term.year, 'order': term.order, 'code': f'{term.order:02d}'},
           'classes': []}
    dept_name = (q.get('department', '') or '').strip()
    if not dept_name:
        return out
    depts = {d.id: d.name for d in db.scalars(select(Department))}
    rows = [c for c in db.scalars(select(Class).where(Class.term_id == term.id, Class.is_published.is_(True)))
            if same_branch(c.branch, branch) and depts.get(c.department_id) == dept_name]
    for c in sorted(rows, key=lambda c: (c.name, c.id)):
        teacher = db.get(Employee, c.teacher_id) if c.teacher_id else None
        out['classes'].append({'name': c.name, 'teacher': teacher.name if teacher else '', 'day': c.day,
                               'start_time': c.start_time, 'class_type': c.class_type, 'gender': c.gender})
    return out


# ===========================================================================
# فهرست و جزئیات کلاس
# ===========================================================================
@router.get('/classes/')
def classes_list(request: Request, db: Session = Depends(get_db),
                 p: Principal | None = Depends(read_open_write_staff)):
    q = request.query_params
    rows = list(db.scalars(select(Class).order_by(Class.created_at.desc(), Class.id.desc())))
    lk = ClassLookups(db)
    if q.get('department'):
        rows = [c for c in rows if c.department_id == _int_or_zero(q['department'])]
    if q.get('department_name'):
        needle = q['department_name'].lower()
        rows = [c for c in rows if needle in (lk.depts[c.department_id].name or '').lower()]
    if q.get('type'):
        rows = [c for c in rows if c.class_type == q['type']]
    if 'is_national' in q:
        want = q['is_national'].lower() in _TRUE_WORDS
        rows = [c for c in rows if c.is_national == want]
    if q.get('branch'):
        rows = [c for c in rows if c.branch == q['branch']]
    if q.get('gender'):
        rows = [c for c in rows if c.gender in (q['gender'], 'مختلط')]
    if 'published' in q:
        want = q['published'].lower() in _TRUE_WORDS
        rows = [c for c in rows if c.is_published == want]
    if q.get('term'):
        rows = [c for c in rows if c.term_id == _int_or_zero(q['term'])]
    if 'mine' in q and q['mine'].lower() in _TRUE_WORDS:
        # امنیت: مدرس از روی نشست پیدا می‌شود، نه شناسه‌ای که کلاینت می‌فرستد
        emp = p.employee if p is not None else None
        rows = [c for c in rows if emp is not None and c.teacher_id == emp.id]
    return [class_out(lk, c) for c in rows]


@router.post('/classes/')
def classes_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal | None = Depends(read_open_write_staff)):
    data = _validate_class(db, body)
    prereqs = data.pop('prerequisites', [])
    _officer_check_branch(db, p, data.get('branch') if 'branch' in body.data else None)
    check_option_perms(p, data)
    if prereqs:
        require_perm(p, 'edu.classes.prereq')
    if not can(p, 'edu.classes.publish'):
        data['is_published'] = True        # کلاس تازه مثل همیشه عمومی است؛ تغییر این کلید دسترسی می‌خواهد
    c = Class(**data)
    db.add(c)
    db.flush()
    _set_prerequisites(db, c, prereqs)
    db.commit()
    _class_audit(request).create(c, 'class_create', 'درج کلاس')
    return JSONResponse(class_out(ClassLookups(db), c), status_code=201)


# مسیرهای ثابت «/classes/...» قبل از «/classes/{pk}/» ثبت می‌شوند (اینجا مسیر ثابتی نیست)
@router.get('/classes/{pk}/')
def classes_get(pk: str, db: Session = Depends(get_db), p: Principal | None = Depends(read_open_write_staff)):
    return class_out(ClassLookups(db), _get_or_404(db, Class, pk, 'Class'))


def _classes_update(request, pk, body, db, p, partial):
    c = _class_for_write(db, p, pk)
    audit = _class_audit(request)
    audit.before(c)
    data = _validate_class(db, body, instance=c, partial=partial)
    prereqs = data.pop('prerequisites', None)
    if 'branch' in data:
        _officer_check_branch(db, p, data['branch'])
    _check_class_update_perms(db, p, c, data, prereqs)
    was_published = c.is_published
    for key, value in data.items():
        setattr(c, key, value)
    if prereqs is not None:
        _set_prerequisites(db, c, prereqs)
    # خاموش شدن کلید «عمومی» = عدم تشکیل کلاس ← برای دانش‌پژوهان ثبت‌نام‌شده اعلان ساخته می‌شود
    if was_published and not c.is_published:
        notify.class_not_held(db, c)
    db.commit()
    audit.update(db, c, 'class_update', 'ویرایش کلاس')
    return class_out(ClassLookups(db), c, partial=partial)


@router.put('/classes/{pk}/')
def classes_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(read_open_write_staff)):
    return _classes_update(request, pk, body, db, p, False)


@router.patch('/classes/{pk}/')
def classes_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal | None = Depends(read_open_write_staff)):
    return _classes_update(request, pk, body, db, p, True)


@router.delete('/classes/{pk}/')
def classes_delete(pk: str, request: Request, db: Session = Depends(get_db),
                   p: Principal | None = Depends(read_open_write_staff)):
    from ..enroll_snapshot import keep_before_class_delete
    c = _class_for_write(db, p, pk)
    if db.scalar(select(func.count(Enrollment.id)).where(Enrollment.class_obj_id == c.id)):
        raise detail_error('این کلاس دانش‌پژوه ثبت‌نام‌شده دارد و حذف نمی‌شود؛ به‌جای آن کلاس را غیرفعال کنید.')
    audit = _class_audit(request)
    audit.before(c)
    keep_before_class_delete(db, [c.id])      # نسخه‌ی ثابت اطلاعات کلاس روی ثبت‌نام‌ها می‌ماند
    db.delete(c)
    db.commit()
    audit.delete('class_delete', 'حذف کلاس')
    return Response(status_code=204)


@router.post('/classes/{pk}/')
def classes_not_allowed(pk: str, request: Request, p: Principal | None = Depends(read_open_write_staff)):
    return _not_allowed(request)


# ===========================================================================
# خروجی ثبت‌نام
# ===========================================================================
class EnrollmentView:
    """ساخت خروجی ثبت‌نام‌ها؛ جست‌وجوها در حافظه‌ی همین درخواست کش می‌شوند."""

    def __init__(self, db: Session):
        self.db = db
        self._ban = {}

    def ban_of(self, member_id):
        if member_id not in self._ban:
            self._ban[member_id] = self.db.scalars(select(MemberBan).where(MemberBan.member_id == member_id)).first()
        return self._ban[member_id]

    def out(self, e: Enrollment):
        db = self.db
        member = db.get(Member, e.member_id)
        user = db.get(User, member.user_id)
        cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
        class_lesson = db.get(Lesson, cls.lesson_id) if cls is not None and cls.lesson_id else None
        lesson = class_lesson if cls is not None else (db.get(Lesson, e.lesson_id) if e.lesson_id else None)
        term = db.get(AcademicTerm, cls.term_id) if cls is not None and cls.term_id else None
        ban = self.ban_of(member.id)
        if cls is not None:
            class_name = cls.name
            dept = db.get(Department, cls.department_id)
            department_name = dept.name
        else:
            class_name = e.class_name or (lesson.name if lesson else (e.lesson_name or 'کلاس حذف‌شده'))
            department_name = (db.get(Department, lesson.department_id).name if lesson else (e.department_name or None))
        online = cls is not None and cls.has_online_exam
        return {
            'id': e.id, 'class_obj': e.class_obj_id, 'lesson': e.lesson_id, 'member': e.member_id,
            'member_name': f'{user.first_name} {user.last_name}', 'member_national_id': member.national_id,
            'member_phone': member.phone, 'is_banned': ban is not None, 'ban_reason': ban.reason if ban else '',
            'ban_by': ban.banned_by if ban else '', 'ban_until': jalali_str(ban.ends_at) if ban else '',
            'enrolled_at': iso(e.enrolled_at), 'score': e.practical_score if online else e.score, 'absent': e.absent,
            'class_name': class_name, 'lesson_name': lesson.name if lesson else (e.lesson_name or None),
            'department_name': department_name, 'branch': cls.branch if cls is not None else (e.branch or None),
            'term_order': term.order if term else e.term_order, 'term_year': term.year if term else e.term_year,
            'class_exists': cls is not None, 'class_is_published': cls.is_published if cls is not None else None,
            'class_type': cls.class_type if cls is not None else (e.class_type or None),
            'duration_hours': duration_hours_raw(cls) if cls is not None else e.duration_hours,
            'practical_score': e.practical_score, 'exam_score': e.exam_score, 'final_score': e.score,
            'no_certificate': bool(cls is not None and class_lesson is not None and class_lesson.no_certificate),
        }


# ===========================================================================
# دانش‌پژوهان یک کلاس
# ===========================================================================
@router.get('/classes/{pk}/students/')
def classes_students(pk: str, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    cls = _get_or_404(db, Class, pk, 'Class')
    teacher = teacher_employee(p)
    scope = officer_scope(db, p)
    is_manager = staff_role(p) is not None and scope is None
    is_officer_of_branch = scope is not None and branch_allowed(scope, cls.branch)
    is_class_teacher = teacher is not None and cls.teacher_id == teacher.id
    if not (is_manager or is_officer_of_branch or is_class_teacher):
        return JSONResponse({'detail': 'شما به لیست دانش‌پژوهان این کلاس دسترسی ندارید.'}, status_code=403)
    rows = db.scalars(select(Enrollment).where(Enrollment.class_obj_id == cls.id)
                      .order_by(Enrollment.enrolled_at.desc(), Enrollment.id.desc()))
    view = EnrollmentView(db)
    return [view.out(e) for e in rows]


# ===========================================================================
# سقف دفعات ثبت‌نام
# ===========================================================================
LIMIT_DEFAULTS = {'in_person': 1, 'virtual': 1, 'seminar': 1, 'total': 3}
LIMIT_FIELDS = ('in_person', 'virtual', 'seminar', 'total')


def get_limits(db: Session, term):
    row = db.scalars(select(TermEnrollmentLimit).where(TermEnrollmentLimit.term_id == term.id)).first() if term else None
    if row is None:
        return dict(LIMIT_DEFAULTS)
    return {f: getattr(row, f) for f in LIMIT_FIELDS}


def check_limit(db: Session, member: Member, term, kind, exclude_class=None):
    """kind: in_person | virtual | seminar. متن خطای فارسی یا None."""
    if term is None:
        return None
    lim = get_limits(db, term)
    q = (select(Class.class_type).join(Enrollment, Enrollment.class_obj_id == Class.id)
         .where(Enrollment.member_id == member.id, Class.term_id == term.id, Class.is_special.is_(False)))
    if exclude_class is not None:
        q = q.where(Class.id != exclude_class.id)
    types = list(db.scalars(q))
    n_in, n_vi = types.count('حضوری'), types.count('مجازی')
    n_se = db.scalar(select(func.count(SeminarEnrollment.id)).join(Seminar, Seminar.id == SeminarEnrollment.seminar_id)
                     .where(SeminarEnrollment.member_id == member.id, Seminar.term_id == term.id,
                            Seminar.is_special.is_(False))) or 0
    used = {'in_person': n_in, 'virtual': n_vi, 'seminar': n_se}
    names = {'in_person': 'کلاس حضوری', 'virtual': 'کلاس مجازی', 'seminar': 'سمینار/کارگاه'}
    if used[kind] >= lim[kind]:
        return (f'در این دوره حداکثر {lim[kind]} بار می‌توانید در {names[kind]} ثبت‌نام کنید '
                f'و این سقف را پر کرده‌اید.')
    if n_in + n_vi + n_se >= lim['total']:
        return (f'در این دوره حداکثر {lim["total"]} بار می‌توانید ثبت‌نام کنید '
                f'و سقف کل ثبت‌نام‌های شما پر شده است.')
    return None


@router.get('/enrollment-limits/')
def limits_get(db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    # «فعال» یعنی طبق «دسترسی به دوره‌ها» دست‌کم در یک شعبه فعال باشد
    all_t = term_access.all_terms(db)
    matrix = term_access.access_matrix(db, all_t, term_access.branch_names(db))
    active_ids = {tid for (tid, _b), ok in matrix.items() if ok}
    terms = [t for t in sorted(all_t, key=lambda t: (-t.year, t.order)) if t.id in active_ids]
    return {'terms': [{'id': t.id, 'year': t.year, 'code': to_persian_digits(t.order), **get_limits(db, t)}
                      for t in terms], 'defaults': LIMIT_DEFAULTS}


@router.post('/enrollment-limits/')
def limits_post(body: Body = Depends(read_body), db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    term = None
    try:
        key = int(body.get('term'))
        term = db.get(AcademicTerm, key) if abs(key) <= 2147483647 else None
    except (TypeError, ValueError):
        pass
    if term is None:
        return JSONResponse({'detail': 'دوره یافت نشد.'}, status_code=400)
    vals = {}
    for f in LIMIT_FIELDS:
        try:
            n = int(body.get(f))
        except (TypeError, ValueError):
            return JSONResponse({'detail': 'همه‌ی مقدارها باید عدد باشند.'}, status_code=400)
        if n < 0 or n > 100:
            return JSONResponse({'detail': 'مقدارها باید بین ۰ تا ۱۰۰ باشند.'}, status_code=400)
        vals[f] = n
    if vals['total'] < 1:
        return JSONResponse({'detail': 'دفعات کل باید حداقل ۱ باشد.'}, status_code=400)
    row = db.scalars(select(TermEnrollmentLimit).where(TermEnrollmentLimit.term_id == term.id)).first()
    if row is None:
        db.add(TermEnrollmentLimit(term_id=term.id, **vals))
    else:
        for k, x in vals.items():
            setattr(row, k, x)
    db.commit()
    return {'id': term.id, **vals}


@router.put('/enrollment-limits/')
@router.patch('/enrollment-limits/')
@router.delete('/enrollment-limits/')
def limits_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)


# ===========================================================================
# ثبت‌نام در کلاس (نقطه‌ی واحد)
# ===========================================================================
def _is_membership_valid(m: Member):
    return m.card_expires_at is None or m.card_expires_at >= today()


def _log_enroll_rejected(request, cls: Class, member: Member, user: User, reason):
    """رد شدن ثبت‌نام در لاگ (کد ملی ثبت می‌شود، کد عضویت هرگز)؛ تکرار عین همان رد در ۱۰ دقیقه ثبت نمی‌شود."""
    name = f'{user.first_name} {user.last_name}'.strip() or member.national_id
    audit_mod.record_dedup(
        request, 'class', 'enroll_rejected', f'رد شدن ثبت‌نام «{name}» در «{cls.name}»: {reason}',
        status='failed', target_type='کلاس', target_id=str(cls.id), target_label=cls.name, branch=cls.branch,
        identifier=member.national_id)


def _age_error(member: Member, user: User, cls: Class):
    """رده‌ی سنی کلاس: اطلاعات عضو باید کامل و سنش در بازه باشد؛ dict خطا یا None."""
    if not cls.age_limit_enabled or cls.min_age is None or cls.max_age is None:
        return None
    missing = member_missing_fields(member, user)
    if missing:
        return {'detail': INCOMPLETE_INFO_MESSAGE, 'incomplete_info': True, 'missing_fields': missing}
    age = jalali_age(parse_jalali_date(member.birth_date))
    if age < cls.min_age or age > cls.max_age:
        return {
            'detail': (f'سن شما ({to_persian_digits(age, pad=0)} سال) خارج از رده سنی این کلاس '
                       f'({to_persian_digits(cls.min_age, pad=0)} تا {to_persian_digits(cls.max_age, pad=0)} سال) است.'),
            'age_not_allowed': True, 'member_age': age, 'min_age': cls.min_age, 'max_age': cls.max_age,
        }
    return None


@router.post('/classes/{pk}/enroll/')
def classes_enroll(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal | None = Depends(current_principal)):
    """
    نقطه‌ی واحد ثبت‌نام: هویت، محرومیت، اعتبار عضویت، رده‌ی سنی، جنسیت، استان، پیش‌نیاز، سقف دفعات و ظرفیت
    را می‌سنجد و رکورد ثبت‌نام را می‌سازد. مدیر/مسئول آموزش از بسته‌بودن ثبت‌نام عمومی و سقف دفعات معاف‌اند.
    """
    cls = _get_or_404(db, Class, pk, 'Class')
    is_staff_request = staff_role(p) is not None

    if not is_staff_request and not public_registration_enabled(db, site_settings(db)):
        return JSONResponse({'detail': 'در حال حاضر ثبت‌نام در کلاس‌ها برای عموم بسته است.'}, status_code=403)

    national_id = str(body.get('national_id') or '').strip()
    membership_code = str(body.get('membership_code') or '').strip()
    if not national_id or not membership_code:
        return JSONResponse({'detail': 'کد ملی و کد عضویت لازم است.'}, status_code=400)

    # جفتِ غلط مثل ورود ناموفق شمرده می‌شود و بعد از چند بار مسدود می‌شود (مدیر/مسئول معاف‌اند)
    ctx = None
    if not is_staff_request:
        ctx, blocked = throttle.guard(national_id)
        if blocked:
            return blocked

    member = db.scalars(select(Member).where(Member.national_id == national_id,
                                              Member.membership_code == membership_code)).first()
    if member is None:
        not_found_msg = 'این کد ملی و کد عضویت در سامانه‌ی اعضا یافت نشد.'
        if ctx is None:
            return JSONResponse({'is_member': False, 'detail': not_found_msg}, status_code=400)
        response = throttle.fail(request, ctx, 'identity_failed',
                                 'تلاش ناموفق برای تأیید هویت هنگام ثبت‌نام (کد ملی و کد عضویت نخواند)',
                                 not_found_msg, 400)
        if response.status_code == 400:
            data = json.loads(response.body)
            data['is_member'] = False
            return JSONResponse(data, status_code=400)
        return response
    if ctx is not None:
        throttle.register_success(ctx['key'])
    user = db.get(User, member.user_id)

    def reject(payload, reason):
        _log_enroll_rejected(request, cls, member, user, reason)
        return JSONResponse(payload, status_code=400)

    ban = db.scalars(select(MemberBan).where(MemberBan.member_id == member.id)).first()
    if ban is not None:
        return reject({'is_member': True, 'is_banned': True, 'ban_reason': ban.reason,
                       'ban_until': jalali_str(ban.ends_at), 'detail': 'این عضو محروم شده است.'}, 'عضو محروم است')
    if not _is_membership_valid(member):
        return reject({'is_member': True, 'is_valid': False, 'detail': 'عضویت این فرد منقضی شده است.'},
                      'عضویت منقضی شده است')
    age_error = None if cls.is_special else _age_error(member, user, cls)
    if age_error:
        return reject(age_error, age_error.get('detail') or 'رده سنی/اطلاعات ناقص')
    # کلاس ویژه‌ی بانوان/آقایان: فقط همان جنسیت (اگر جنسیتِ دانش‌پژوه ثبت شده باشد)
    need = {'مردانه': 'مرد', 'زنانه': 'زن'}.get(cls.gender)
    if need and not cls.is_special and member.gender and member.gender != need:
        who = 'بانوان' if need == 'زن' else 'آقایان'
        return reject({'detail': f'این کلاس فقط برای {who} است و امکان ثبت‌نام شما در آن وجود ندارد.',
                       'wrong_gender': True}, f'کلاس ویژه‌ی {who} است')
    # محدودیت استان: فقط کلاس‌های «مجازیِ استانی»
    if cls.class_type == 'مجازی' and not cls.is_national and not cls.is_special:
        canonical = canonical_branch_name(db, cls.branch) or (cls.branch or '').strip()
        class_branch = db.scalars(select(Branch).where(Branch.name == canonical)).first()
        class_province = (class_branch.province if class_branch else '') or ''
        member_province = (member.province or '').strip()
        if class_province and member_province and class_province != member_province:
            return reject({'detail': 'استان انتخاب‌شده جزو استان‌های قابل ثبت‌نام برای شما نیست.',
                           'wrong_province': True, 'class_province': class_province,
                           'member_province': member_province},
                          f'استان کلاس ({class_province}) با استان دانش‌پژوه ({member_province}) نمی‌خواند')
    # پیش‌نیازها (در دوره‌ی ویژه بررسی نمی‌شود)
    prereq_ids = [] if cls.is_special else list(db.scalars(select(ClassPrereq.lesson_id).where(ClassPrereq.class_id == cls.id)))
    prereq_lessons = sorted((db.get(Lesson, i) for i in prereq_ids), key=lambda l: l.id)
    if prereq_lessons:
        missing = []
        for les in prereq_lessons:
            passed = db.scalars(select(Enrollment.id).where(
                Enrollment.lesson_id == les.id, Enrollment.member_id == member.id, Enrollment.absent.is_(False),
                Enrollment.score > 74)).first() is not None or db.scalars(select(PlacementAttempt.id).where(
                    PlacementAttempt.lesson_id == les.id, PlacementAttempt.member_id == member.id,
                    PlacementAttempt.status == 'passed')).first() is not None
            if not passed:
                missing.append(les)
        if cls.prerequisite_mode == 'any' and len(missing) < len(prereq_lessons):
            missing = []
        if missing:
            names = '، '.join(l.name for l in missing)
            return reject({
                'detail': 'برای ثبت‌نام در این کلاس، باید ابتدا درس‌های پیش‌نیاز آن را با نمره‌ی قبولی گذرانده باشید.',
                'prerequisite_required': True, 'prerequisite_id': missing[0].id, 'prerequisite_name': missing[0].name,
                'prerequisite_mode': cls.prerequisite_mode,
                'prerequisites_missing': [{'id': l.id, 'name': l.name} for l in missing],
            }, f'پیش‌نیاز «{names}» را با نمره‌ی قبولی نگذرانده است')
    # سقف دفعات ثبت‌نام در هر دوره (فقط ثبت‌نام عمومی)
    if not is_staff_request and not cls.is_special:
        term = db.get(AcademicTerm, cls.term_id) if cls.term_id else None
        limit_error = check_limit(db, member, term, 'virtual' if cls.class_type == 'مجازی' else 'in_person',
                                  exclude_class=cls)
        if limit_error:
            return reject({'detail': limit_error, 'enroll_limit': True}, limit_error)
    enrolled = db.scalar(select(func.count(Enrollment.id)).where(Enrollment.class_obj_id == cls.id)) or 0
    if enrolled >= cls.capacity:
        return reject({'detail': 'ظرفیت این کلاس تکمیل شده است.'}, 'ظرفیت کلاس تکمیل است')
    if db.scalars(select(Enrollment.id).where(Enrollment.class_obj_id == cls.id,
                                              Enrollment.member_id == member.id)).first() is not None:
        return reject({'detail': 'قبلاً در این کلاس ثبت‌نام کرده‌اید.', 'already_enrolled': True},
                      'قبلاً در این کلاس ثبت‌نام کرده است')

    enrollment = Enrollment(class_obj_id=cls.id, lesson_id=cls.lesson_id, member_id=member.id)
    fill_snapshot(db, enrollment, cls)        # نسخه‌ی ثابت اطلاعات کلاس برای سوابق
    db.add(enrollment)
    db.commit()
    member_name = f'{user.first_name} {user.last_name}'.strip() or member.national_id
    if is_staff_request:
        actor_name, actor_role, _ = audit_mod.actor_info(p)
        source_label = f'ثبت‌نام توسط {actor_name} ({actor_role})' if actor_name else 'ثبت‌نام توسط کارمند'
    else:
        source_label = 'ثبت‌نام اینترنتی (خودِ دانش‌پژوه از سایت)'
    audit_mod.record(request, 'class', 'class_enroll', f'ثبت‌نام «{member_name}» در «{cls.name}»',
                     target_type='کلاس', target_id=str(cls.id), target_label=cls.name, branch=cls.branch,
                     identifier=member.national_id,
                     changes=[{'field': 'نحوه‌ی ثبت‌نام', 'old': '', 'new': source_label}])
    return JSONResponse(EnrollmentView(db).out(enrollment), status_code=201)


# ===========================================================================
# ثبت‌نام‌ها (مشاهده، نمره/غیبت، حذف)
# ===========================================================================
TEACHER_EDITABLE_FIELDS = {'score', 'absent'}


def _visible_enrollments(db: Session, p, request_query=None):
    """ثبت‌نام‌های قابل‌دیدنِ این کاربر (به ترتیب جدیدترین)."""
    rows = list(db.scalars(select(Enrollment).order_by(Enrollment.enrolled_at.desc(), Enrollment.id.desc())))
    if staff_role(p) is not None:
        q = request_query or {}
        members = {m.id: m for m in db.scalars(select(Member))}
        if q.get('member_national_id'):
            rows = [e for e in rows if members[e.member_id].national_id == q['member_national_id']]
        if q.get('member_membership_code'):
            rows = [e for e in rows if members[e.member_id].membership_code == q['member_membership_code']]
        scope = officer_scope(db, p)
        if scope is not None:
            if not scope:
                return []
            classes = {c.id: c for c in db.scalars(select(Class))}
            lessons = {l.id: l for l in db.scalars(select(Lesson))}
            class_branches = {c.branch for c in classes.values() if branch_allowed(scope, c.branch)}

            def mine(e):
                if e.class_obj_id is not None:
                    c = classes.get(e.class_obj_id)
                    return c is not None and c.branch in class_branches
                lesson = lessons.get(e.lesson_id) if e.lesson_id else None
                if lesson is not None and branch_allowed(scope, lesson.branch):
                    return True
                return e.branch in class_branches
            rows = [e for e in rows if mine(e)]
        return rows
    member = member_of(p)
    if member is not None:
        return [e for e in rows if e.member_id == member.id]
    teacher = teacher_employee(p)
    if teacher is not None:
        classes = {c.id: c for c in db.scalars(select(Class))}
        return [e for e in rows if e.class_obj_id in classes and classes[e.class_obj_id].teacher_id == teacher.id]
    return []


def _enrollment_or_404(db, p, pk, query=None):
    e = _get_or_404(db, Enrollment, pk, 'Enrollment')
    if e.id not in {x.id for x in _visible_enrollments(db, p, query)}:
        raise not_found('Enrollment')
    return e


def _require_login(p):
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    return p


def _enrollment_label(db):
    def label(e):
        member = db.get(Member, e.member_id)
        user = db.get(User, member.user_id)
        cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
        lesson = db.get(Lesson, e.lesson_id) if e.lesson_id else None
        klass = cls.name if cls else (lesson.name if lesson else '')
        return f'{user.first_name} {user.last_name} — {klass}'.strip()
    return label


def _enrollment_branch(db):
    def branch(e):
        cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
        if cls:
            return cls.branch
        lesson = db.get(Lesson, e.lesson_id) if e.lesson_id else None
        return lesson.branch if lesson else ''
    return branch


def _enrollment_audit(request, db):
    return Audit(request, 'class', 'ثبت‌نام دانش‌پژوه', label_func=_enrollment_label(db),
                 branch_func=_enrollment_branch(db), skip=('member_id', 'class_obj_id', 'lesson_id'), fk_text=fk_text)


@router.get('/enrollments/')
def enrollments_list(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _require_login(p)
    view = EnrollmentView(db)
    return [view.out(e) for e in _visible_enrollments(db, p, dict(request.query_params))]


@router.get('/enrollments/{pk}/')
def enrollments_get(pk: str, request: Request, db: Session = Depends(get_db),
                    p: Principal | None = Depends(current_principal)):
    _require_login(p)
    return EnrollmentView(db).out(_enrollment_or_404(db, p, pk, dict(request.query_params)))


@router.patch('/enrollments/{pk}/')
def enrollments_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal | None = Depends(current_principal)):
    _require_login(p)
    # ثبت نمره/غیبت فقط کارکنان و مدرسِ همان کلاس؛ دانش‌پژوه هرگز
    if staff_role(p) is None:
        if teacher_employee(p) is None:
            return JSONResponse({'detail': 'شما اجازه‌ی ویرایش ندارید.'}, status_code=403)
        if set(body.data.keys()) - TEACHER_EDITABLE_FIELDS:
            return JSONResponse({'detail': 'مدرس فقط نمره و غیبت را می‌تواند تغییر دهد.'}, status_code=403)
    e = _enrollment_or_404(db, p, pk, dict(request.query_params))
    if {'class_obj', 'lesson', 'member'} & set(body.data.keys()):
        require_perm(p, 'edu.classes.students.add')      # جابه‌جا کردن ثبت‌نام
    audit = _enrollment_audit(request, db)
    audit.before(e)

    v = Validator(body, True)
    vfields.pk(v, 'class_obj', db, Class, required=False, allow_null=True)
    vfields.pk(v, 'lesson', db, Lesson, required=False, allow_null=True)
    vfields.pk(v, 'member', db, Member)
    vfields.integer(v, 'score', minimum=0, maximum=32767, allow_null=True)
    vfields.boolean(v, 'absent')
    data = v.finish()
    # یکتایی (کلاس، دانش‌پژوه)
    if 'class_obj' in data or 'member' in data:
        cls_obj = data['class_obj'] if 'class_obj' in data else (db.get(Class, e.class_obj_id) if e.class_obj_id else None)
        mem_id = data['member'].id if 'member' in data else e.member_id
        if cls_obj is not None:
            dup = db.scalars(select(Enrollment.id).where(Enrollment.class_obj_id == cls_obj.id,
                                                          Enrollment.member_id == mem_id, Enrollment.id != e.id)).first()
            if dup is not None:
                raise ApiError({'non_field_errors': ['فیلدهای class_obj, member باید یک مجموعه یکتا باشند.']}, 400)
    if data.get('absent'):
        data['score'] = 0           # غایب همیشه نمره‌ی صفر دارد
    cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
    online = cls is not None and cls.has_online_exam
    if online and 'score' in data:
        value = data.pop('score')
        if value is not None and value > 50:
            raise ApiError({'score': 'در کلاس دارای آزمون آنلاین، نمره‌ی عملی حداکثر ۵۰ است.'}, 400)
        data['practical_score'] = value
    for key, value in data.items():
        if key in ('class_obj', 'lesson', 'member'):
            setattr(e, f'{key}_id', value.id if value is not None else None)
        else:
            setattr(e, key, value)
    if online:
        if e.absent:
            e.practical_score = 0
        _recompute_score(db, e)
    db.flush()
    # غایب‌شدن در کلاس = محرومیت خودکار از ثبت‌نام (اگر فرد از قبل محروم نباشد)
    if e.absent:
        _auto_ban(db, e)
    db.commit()
    audit.update(db, e, 'enrollment_update', 'ثبت/ویرایش نتیجه‌ی دانش‌پژوه در کلاس')
    return EnrollmentView(db).out(e)


def _recompute_score(db: Session, e: Enrollment):
    """نمره‌ی نهایی از اجزا: غایب ۰؛ کلاس با آزمون آنلاین: عملی + آزمون (فقط وقتی هر دو ثبت شده باشند)."""
    if e.absent:
        e.score = 0
        return
    cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
    if cls is not None and cls.has_online_exam:
        if e.practical_score is not None and e.exam_score is not None:
            e.score = e.practical_score + e.exam_score
        else:
            e.score = None


def _auto_ban(db: Session, e: Enrollment):
    """محرومیت خودکار غیبت: دلیل = عدم حضور در کلاسِ ترم/سال؛ توسط = شعبه‌ی کلاس؛ مدتش ۹۰ روز."""
    cls = db.get(Class, e.class_obj_id) if e.class_obj_id else None
    term = db.get(AcademicTerm, cls.term_id) if cls is not None and cls.term_id else None
    reason = 'عدم حضور در کلاس'
    if term is not None:
        reason += f' ترم {term.order:02d} سال {term.year}'
    lesson = db.get(Lesson, e.lesson_id) if e.lesson_id else None
    branch = (cls.branch if cls is not None else (lesson.branch if lesson else '')) or ''
    if db.scalars(select(MemberBan.id).where(MemberBan.member_id == e.member_id)).first() is None:
        ban = MemberBan(member_id=e.member_id, reason=reason, banned_by=f'شعبه {branch}' if branch else '',
                        ends_at=today() + datetime.timedelta(days=auto_ban_days()))
        db.add(ban)
        notify.ban_notice(db, ban)


@router.delete('/enrollments/{pk}/')
def enrollments_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    e = _enrollment_or_404(db, p, pk, dict(request.query_params))
    audit = _enrollment_audit(request, db)
    audit.before(e)
    db.delete(e)
    db.commit()
    audit.delete('enrollment_delete', 'حذف دانش‌پژوه از کلاس')
    return Response(status_code=204)


@router.put('/enrollments/{pk}/')
@router.post('/enrollments/{pk}/')
def enrollments_detail_not_allowed(pk: str, request: Request, p: Principal | None = Depends(current_principal)):
    _require_login(p)
    return _not_allowed(request)


@router.post('/enrollments/')
def enrollments_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    _require_login(p)
    return _not_allowed(request)
