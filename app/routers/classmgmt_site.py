# -*- coding: utf-8 -*-
"""
بخش دیگر class_management/views.py جنگو:

  /api/classmgmt/seminars/            سمینار/کارگاه (+ students و enroll)
  /api/classmgmt/slides/              اسلایدهای صفحه‌ی اصلی (مدیر کل) (+ reorder, restore-departments, duplicate)
  /api/classmgmt/slideshow/settings/  تنظیمات اسلایدشو (مدیر کل)
  /api/classmgmt/slideshow/public/    اسلایدهای فعالِ همین لحظه (عمومی)
  /api/classmgmt/rules/               قوانین و مقررات (خواندن عمومی، ویرایش مدیر کل)
  /api/classmgmt/announcements/       اطلاعیه‌ها (مدیر و مسئول آموزش)
  /api/classmgmt/announcements-public/ اطلاعیه‌های عمومیِ صفحه‌ی کلاس‌ها
  /api/classmgmt/dashboard-stats/     آمار بالای داشبورد مدیر کل
"""
import datetime
import io
import json
import os
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import throttle, vfields
from ..auth import Principal, current_principal
from ..ban_utils import jalali_str
from ..class_common import public_registration_enabled, site_settings
from ..common import (detail_error, 
    MSG_NULL, MSG_REQUIRED, ApiError, Audit, Body, FieldError, Validator, _MISSING, delete_media, forbidden, iso,
    media_url, not_found, read_body, save_upload,
)
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..default_rules import DEFAULT_RULES
from ..models import (
    AcademicTerm, Announcement, AuditLog, Branch, Department, Employee, Enrollment, Lesson, Member, MemberBan, Seminar,
    SeminarEnrollment, SeminarSession, Slide, User,
)
from ..permissions import (
    NOT_AUTH, ROLE_MANAGER, ROLE_OFFICER, canonical_branch_name, officer_branch_name, officer_branches, read_open_write_manager,
    read_open_write_staff, require_manager, require_staff, same_branch, staff_role, teacher_employee,
)
from ..slide_defaults import DEPT_COLORS, DEPT_SLIDES
from ..utils import gregorian_to_jalali, to_persian_digits
from ..sections import can, require_perm
from .classmgmt_classes import (
    OFFICER_ONLY_OWN_BRANCH, _get_or_404, _not_allowed, check_limit, check_option_perms,
)

router = APIRouter(prefix='/api/classmgmt')

CLASS_TYPES = ('حضوری', 'مجازی')
_TRUE_WORDS = ('1', 'true', 'yes')


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _utc_iso(dt):
    """مثل رندر JSON خودِ DRF برای تاریخ‌وساعتِ UTC (پسوند Z، بدون تبدیل به وقت تهران)."""
    if dt is None:
        return None
    text = dt.replace(tzinfo=datetime.timezone.utc).isoformat()
    return text[:-6] + 'Z' if text.endswith('+00:00') else text


# ===========================================================================
# سمینار / کارگاه
# ===========================================================================
def seminar_fk_text(obj, col, value):
    """متن کلید خارجی سمینار در «قبل و بعد» لاگ؛ مثل str(شیء) در جنگو."""
    from sqlalchemy.orm import object_session
    from ..class_common import fk_text
    session = object_session(obj)
    try:
        target = next(iter(col.foreign_keys)).column.table.name
        if session is not None:
            if target == 'academic_calendar_academicterm':
                t = session.get(AcademicTerm, value)
                return f'دوره {to_persian_digits(t.order)} - سال {t.year}' if t else value
            if target == 'core_employee':
                e = session.get(Employee, value)
                return f'{e.name} ({e.role})' if e else value
    except Exception:
        pass
    return fk_text(obj, col, value)


def _seminar_audit(request):
    return Audit(request, 'class', 'سمینار/کارگاه', fk_text=seminar_fk_text)


class SeminarLookups:
    """داده‌های جانبی سمینارها یک‌جا بار می‌شوند."""

    def __init__(self, db: Session):
        self.lessons = {l.id: l for l in db.scalars(select(Lesson))}
        self.depts = {d.id: d for d in db.scalars(select(Department))}
        self.employees = {e.id: e for e in db.scalars(select(Employee))}
        self.terms = {t.id: t for t in db.scalars(select(AcademicTerm))}
        self.counts = dict(db.execute(select(SeminarEnrollment.seminar_id, func.count(SeminarEnrollment.id))
                                      .where(SeminarEnrollment.seminar_id.is_not(None))
                                      .group_by(SeminarEnrollment.seminar_id)).all())
        self.sessions = {}
        for s in db.scalars(select(SeminarSession).order_by(SeminarSession.date, SeminarSession.start_time,
                                                            SeminarSession.id)):
            self.sessions.setdefault(s.seminar_id, []).append(s)


def seminar_out(lk: SeminarLookups, s: Seminar, partial=False):
    lesson = lk.lessons.get(s.lesson_id) if s.lesson_id else None
    teacher = lk.employees.get(s.teacher_id) if s.teacher_id else None
    term = lk.terms.get(s.term_id) if s.term_id else None
    enrolled = lk.counts.get(s.id, 0)
    out = {
        'id': s.id, 'name': s.name, 'department': s.department_id, 'department_name': lk.depts[s.department_id].name,
        'lesson': s.lesson_id, 'class_type': s.class_type, 'is_national': s.is_national, 'is_special': s.is_special,
        'branch': s.branch, 'term': s.term_id, 'teacher': s.teacher_id, 'capacity': s.capacity,
        'description': s.description, 'is_published': s.is_published, 'enrolled_count': enrolled,
        'is_full': enrolled >= s.capacity,
        'sessions': [{'id': x.id, 'date': x.date, 'start_time': x.start_time, 'end_time': x.end_time}
                     for x in lk.sessions.get(s.id, [])],
    }
    # DRF: فیلد فقط‌خواندنیِ دارای default، وقتی رابطه خالی است None می‌شود (در PATCH کلاً حذف می‌شود)
    for key, value in (('lesson_name', lesson.name if lesson else None),
                       ('teacher_name', teacher.name if teacher else None),
                       ('term_order', term.order if term else None), ('term_year', term.year if term else None)):
        if value is not None or not partial:
            out[key] = value
    return out


def _validate_sessions(v: Validator):
    """sessions: فهرست تو در تو (ListSerializer در DRF) با پیام‌های خطای هر ردیف."""
    raw = v._raw('sessions')
    if raw is _MISSING:
        if not v.partial:
            v._error('sessions', MSG_REQUIRED)
        return
    if raw is None:
        v._error('sessions', MSG_NULL)
        return
    if not isinstance(raw, list):
        v.errors['sessions'] = {'non_field_errors': [
            f'باید یک لیست از مقادیر ارسال شود اما یک «{type(raw).__name__}» دریافت شد.']}
        return
    items, errors = [], {}
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors[str(i)] = {'non_field_errors': [
                f'داده نامعتبر. باید دیکشنری ارسال می شد، اما {type(item).__name__} ارسال شده است.']}
            continue
        sub = Validator(Body(item, {}), False)
        sub.char('date', max_length=20)
        sub.char('start_time', max_length=10)
        sub.char('end_time', max_length=10)
        if sub.errors:
            errors[str(i)] = sub.errors
        else:
            items.append(sub.out)
    if errors:
        v.errors['sessions'] = errors
        return
    if not items:
        v.errors['sessions'] = ['حداقل یک روزِ برگزاری لازم است.']
        return
    v.out['sessions'] = items


def _validate_seminar(db: Session, body: Body, instance: Seminar | None = None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=200)
    vfields.pk(v, 'department', db, Department)
    vfields.pk(v, 'lesson', db, Lesson, required=False, allow_null=True)
    vfields.choice(v, 'class_type', CLASS_TYPES, default='حضوری')
    vfields.boolean(v, 'is_national', default=False)
    vfields.boolean(v, 'is_special', default=False)
    v.char('branch', required=False, allow_blank=True, max_length=100)
    vfields.pk(v, 'term', db, AcademicTerm, required=False, allow_null=True)
    vfields.pk(v, 'teacher', db, Employee, required=False, allow_null=True)
    vfields.integer(v, 'capacity', minimum=0, required=True)
    v.char('description', required=False, allow_blank=True, default='')
    vfields.boolean(v, 'is_published', default=True)
    _validate_sessions(v)
    out = v.finish()
    if instance is not None:
        out = {k: x for k, x in out.items() if k in body.data}      # مقدار پیش‌فرض فقط هنگام ساخت
    return out


def _seminar_officer_check(db, p, branch):
    if not branch_allowed(officer_scope(db, p), branch):
        raise forbidden(OFFICER_ONLY_OWN_BRANCH)


def _seminar_for_write(db, p, pk):
    """مسئول آموزش فقط سمینارهای شعبه‌ی خودش را می‌بیند (وگرنه ۴۰۴)."""
    s = _get_or_404(db, Seminar, pk, 'Seminar')
    if not branch_allowed(officer_scope(db, p), s.branch):
        raise not_found('Seminar')
    return s


def _write_sessions(db: Session, s: Seminar, items):
    for old in db.scalars(select(SeminarSession).where(SeminarSession.seminar_id == s.id)):
        db.delete(old)
    db.flush()
    for it in items:
        db.add(SeminarSession(seminar_id=s.id, **it))


@router.get('/seminars/')
def seminars_list(request: Request, db: Session = Depends(get_db),
                  p: Principal | None = Depends(read_open_write_staff)):
    q = request.query_params
    rows = list(db.scalars(select(Seminar).order_by(Seminar.created_at.desc(), Seminar.id.desc())))
    if q.get('branch'):
        rows = [s for s in rows if s.branch == q['branch']]
    if q.get('term'):
        try:
            tid = int(q['term'])
        except ValueError:
            tid = 0
        rows = [s for s in rows if s.term_id == tid]
    if q.get('class_type'):
        rows = [s for s in rows if s.class_type == q['class_type']]
    if 'published' in q:
        want = q['published'].lower() in _TRUE_WORDS
        rows = [s for s in rows if s.is_published == want]
    lk = SeminarLookups(db)
    return [seminar_out(lk, s) for s in rows]


@router.post('/seminars/')
def seminars_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal | None = Depends(read_open_write_staff)):
    data = _validate_seminar(db, body)
    sessions = data.pop('sessions')
    _seminar_officer_check(db, p, data.get('branch'))
    check_option_perms(p, data)
    if not can(p, 'edu.classes.publish'):
        data['is_published'] = True
    for key in ('department', 'lesson', 'term', 'teacher'):
        if key in data:
            obj = data.pop(key)
            data[f'{key}_id'] = obj.id if obj is not None else None
    s = Seminar(**data)
    db.add(s)
    db.flush()
    _write_sessions(db, s, sessions)
    db.commit()
    _seminar_audit(request).create(s, 'seminar_create', 'افزودن سمینار/کارگاه')
    return JSONResponse(seminar_out(SeminarLookups(db), s), status_code=201)


@router.get('/seminars/{pk}/')
def seminars_get(pk: str, db: Session = Depends(get_db), p: Principal | None = Depends(read_open_write_staff)):
    return seminar_out(SeminarLookups(db), _get_or_404(db, Seminar, pk, 'Seminar'))


def _seminars_update(request, pk, body, db, p, partial):
    s = _seminar_for_write(db, p, pk)
    audit = _seminar_audit(request)
    audit.before(s)
    data = _validate_seminar(db, body, instance=s, partial=partial)
    sessions = data.pop('sessions', None)
    if 'branch' in data:
        _seminar_officer_check(db, p, data['branch'])
    for key in ('department', 'lesson', 'term', 'teacher'):
        if key in data:
            obj = data.pop(key)
            data[f'{key}_id'] = obj.id if obj is not None else None
    changed = {k for k, value in data.items() if value != getattr(s, k)}
    if 'is_published' in changed:
        require_perm(p, 'edu.classes.publish')
    check_option_perms(p, data, s)
    if sessions is not None:
        old = sorted((x.date, x.start_time, x.end_time)
                     for x in db.scalars(select(SeminarSession).where(SeminarSession.seminar_id == s.id)))
        if old != sorted((x['date'], x['start_time'], x['end_time']) for x in sessions):
            changed.add('sessions')
    if changed - {'is_published'}:
        require_perm(p, 'edu.classes.seminar')
    for key, value in data.items():
        setattr(s, key, value)
    if sessions is not None:
        _write_sessions(db, s, sessions)
    db.commit()
    audit.update(db, s, 'seminar_update', 'ویرایش سمینار/کارگاه')
    return seminar_out(SeminarLookups(db), s, partial=partial)


@router.put('/seminars/{pk}/')
def seminars_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal | None = Depends(read_open_write_staff)):
    return _seminars_update(request, pk, body, db, p, False)


@router.patch('/seminars/{pk}/')
def seminars_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal | None = Depends(read_open_write_staff)):
    return _seminars_update(request, pk, body, db, p, True)


@router.delete('/seminars/{pk}/')
def seminars_delete(pk: str, request: Request, db: Session = Depends(get_db),
                    p: Principal | None = Depends(read_open_write_staff)):
    s = _seminar_for_write(db, p, pk)
    if db.scalar(select(func.count(SeminarEnrollment.id)).where(SeminarEnrollment.seminar_id == s.id)):
        raise detail_error('این سمینار دانش‌پژوه ثبت‌نام‌شده دارد و حذف نمی‌شود؛ به‌جای آن آن را غیرفعال کنید.')
    audit = _seminar_audit(request)
    audit.before(s)
    # ثبت‌نام‌های سمینار می‌مانند و فقط ارجاعشان خالی می‌شود (SET_NULL)
    for e in db.scalars(select(SeminarEnrollment).where(SeminarEnrollment.seminar_id == s.id)):
        e.seminar_id = None
    db.flush()
    db.delete(s)
    db.commit()
    audit.delete('seminar_delete', 'حذف سمینار/کارگاه')
    return Response(status_code=204)


@router.post('/seminars/{pk}/')
def seminars_not_allowed(pk: str, request: Request, p: Principal | None = Depends(read_open_write_staff)):
    return _not_allowed(request)


def seminar_enrollment_out(db: Session, e: SeminarEnrollment):
    member = db.get(Member, e.member_id)
    user = db.get(User, member.user_id) if member and member.user_id else None
    seminar = db.get(Seminar, e.seminar_id) if e.seminar_id else None
    name = f'{user.first_name} {user.last_name}'.strip() if user else ''
    return {'id': e.id, 'seminar': e.seminar_id, 'seminar_name': seminar.name if seminar else None,
            'member': e.member_id, 'member_name': name, 'member_national_id': member.national_id,
            'member_phone': member.phone, 'enrolled_at': iso(e.enrolled_at)}


@router.get('/seminars/{pk}/students/')
def seminars_students(pk: str, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    s = _get_or_404(db, Seminar, pk, 'Seminar')
    teacher = teacher_employee(p)
    scope = officer_scope(db, p)
    is_manager = staff_role(p) is not None and scope is None
    is_officer_of_branch = scope is not None and branch_allowed(scope, s.branch)
    is_seminar_teacher = teacher is not None and s.teacher_id == teacher.id
    if not (is_manager or is_officer_of_branch or is_seminar_teacher):
        return JSONResponse({'detail': 'شما به لیست شرکت‌کنندگان این سمینار دسترسی ندارید.'}, status_code=403)
    rows = db.scalars(select(SeminarEnrollment).where(SeminarEnrollment.seminar_id == s.id)
                      .order_by(SeminarEnrollment.id))
    return [seminar_enrollment_out(db, e) for e in rows]


def _log_seminar_rejected(request, s: Seminar, member: Member, user: User, reason):
    name = f'{user.first_name} {user.last_name}'.strip() or member.national_id
    audit_mod.record_dedup(
        request, 'class', 'seminar_enroll_rejected', f'رد شدن ثبت‌نام «{name}» در سمینار «{s.name}»: {reason}',
        status='failed', target_type='سمینار', target_id=str(s.id), target_label=s.name, branch=s.branch,
        identifier=member.national_id)


@router.post('/seminars/{pk}/enroll/')
def seminars_enroll(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal | None = Depends(current_principal)):
    """ثبت‌نام در سمینار؛ مثل کلاس ولی بدون رده‌ی سنی، جنسیت و پیش‌نیاز."""
    s = _get_or_404(db, Seminar, pk, 'Seminar')
    is_staff_request = staff_role(p) is not None
    if not is_staff_request and not public_registration_enabled(db, site_settings(db)):
        return JSONResponse({'detail': 'در حال حاضر ثبت‌نام در سمینارها و کارگاه‌ها برای عموم بسته است.'},
                            status_code=403)
    national_id = str(body.get('national_id') or '').strip()
    membership_code = str(body.get('membership_code') or '').strip()
    if not national_id or not membership_code:
        return JSONResponse({'detail': 'کد ملی و کد عضویت لازم است.'}, status_code=400)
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
                                 'تلاش ناموفق برای تأیید هویت هنگام ثبت‌نام سمینار (کد ملی و کد عضویت نخواند)',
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
        _log_seminar_rejected(request, s, member, user, reason)
        return JSONResponse(payload, status_code=400)

    from .classmgmt_classes import _is_membership_valid
    ban = db.scalars(select(MemberBan).where(MemberBan.member_id == member.id)).first()
    if ban is not None:
        return reject({'is_member': True, 'is_banned': True, 'ban_reason': ban.reason,
                       'ban_until': jalali_str(ban.ends_at), 'detail': 'این عضو محروم شده است.'}, 'عضو محروم است')
    if not _is_membership_valid(member):
        return reject({'is_member': True, 'is_valid': False, 'detail': 'عضویت این فرد منقضی شده است.'},
                      'عضویت منقضی شده است')
    # قاعده‌ی استانِ کلاس‌های مجازی
    if s.class_type == 'مجازی' and not s.is_national and not s.is_special:
        canonical = canonical_branch_name(db, s.branch) or (s.branch or '').strip()
        branch = db.scalars(select(Branch).where(Branch.name == canonical)).first()
        seminar_province = (branch.province if branch else '') or ''
        member_province = (member.province or '').strip()
        if seminar_province and member_province and seminar_province != member_province:
            return reject({'detail': 'استان انتخاب‌شده جزو استان‌های قابل ثبت‌نام برای شما نیست.',
                           'wrong_province': True, 'class_province': seminar_province,
                           'member_province': member_province},
                          f'استان سمینار ({seminar_province}) با استان دانش‌پژوه ({member_province}) نمی‌خواند')
    enrolled = db.scalar(select(func.count(SeminarEnrollment.id)).where(SeminarEnrollment.seminar_id == s.id)) or 0
    if enrolled >= s.capacity:
        return reject({'detail': 'ظرفیت این سمینار/کارگاه تکمیل شده است.'}, 'ظرفیت سمینار تکمیل است')
    if db.scalars(select(SeminarEnrollment.id).where(SeminarEnrollment.seminar_id == s.id,
                                                     SeminarEnrollment.member_id == member.id)).first() is not None:
        return reject({'detail': 'قبلاً در این سمینار/کارگاه ثبت‌نام کرده‌اید.', 'already_enrolled': True},
                      'قبلاً در این سمینار ثبت‌نام کرده است')
    if not is_staff_request and not s.is_special:
        term = db.get(AcademicTerm, s.term_id) if s.term_id else None
        limit_error = check_limit(db, member, term, 'seminar')
        if limit_error:
            return reject({'detail': limit_error, 'enroll_limit': True}, limit_error)
    enrollment = SeminarEnrollment(seminar_id=s.id, member_id=member.id)
    db.add(enrollment)
    db.commit()
    member_name = f'{user.first_name} {user.last_name}'.strip() or member.national_id
    if is_staff_request:
        actor_name, actor_role, _ = audit_mod.actor_info(p)
        source_label = f'ثبت‌نام توسط {actor_name} ({actor_role})' if actor_name else 'ثبت‌نام توسط کارمند'
    else:
        source_label = 'ثبت‌نام اینترنتی (خودِ دانش‌پژوه از سایت)'
    audit_mod.record(request, 'class', 'seminar_enroll', f'ثبت‌نام «{member_name}» در سمینار «{s.name}»',
                     target_type='سمینار', target_id=str(s.id), target_label=s.name, branch=s.branch,
                     identifier=member.national_id,
                     changes=[{'field': 'نحوه‌ی ثبت‌نام', 'old': '', 'new': source_label}])
    return JSONResponse(seminar_enrollment_out(db, enrollment), status_code=201)


@router.get('/seminars/{pk}/enroll/')
@router.put('/seminars/{pk}/enroll/')
@router.patch('/seminars/{pk}/enroll/')
@router.delete('/seminars/{pk}/enroll/')
@router.post('/seminars/{pk}/students/')
@router.put('/seminars/{pk}/students/')
@router.patch('/seminars/{pk}/students/')
@router.delete('/seminars/{pk}/students/')
def seminars_action_not_allowed(pk: str, request: Request, p: Principal | None = Depends(read_open_write_staff)):
    return _not_allowed(request)


# ===========================================================================
# اسلایدها
# ===========================================================================
SLIDE_POSITIONS = ('right', 'center', 'left')
SLIDE_COLORS = ('light', 'dark')
MAX_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_FORMATS = ('JPEG', 'PNG', 'WEBP')
DATETIME_ERROR = ('فرمت Datetime اشتباه است. از یکی از این فرمت ها استفاده کنید: '
                  'YYYY-MM-DDThh:mm[:ss[.uuuuuu]][+HH:MM|-HH:MM|Z].')


def slide_status(s: Slide, now=None):
    """وضعیت نمایش: inactive / scheduled / expired / live (همه‌ی زمان‌ها UTC بدون منطقه)."""
    now = now or _now()
    if not s.is_active:
        return 'inactive'
    if s.start_at and s.start_at > now:
        return 'scheduled'
    if s.end_at and s.end_at < now:
        return 'expired'
    return 'live'


def slide_out(request: Request, s: Slide):
    colors = DEPT_COLORS.get(s.dept_key, ('', '')) if s.dept_key else None
    return {
        'id': s.id, 'title': s.title, 'subtitle': s.subtitle, 'image_url': media_url(request, s.image),
        'mobile_image_url': media_url(request, s.mobile_image), 'alt_text': s.alt_text,
        'button_text': s.button_text, 'link_url': s.link_url, 'open_new_tab': s.open_new_tab,
        'text_position': s.text_position, 'text_color': s.text_color, 'overlay': s.overlay, 'order': s.order,
        'is_active': s.is_active, 'start_at': iso(s.start_at), 'end_at': iso(s.end_at), 'status': slide_status(s),
        'created_at': iso(s.created_at), 'dept_key': s.dept_key,
        'dept_from': colors[0] if colors else None, 'dept_to': colors[1] if colors else None,
    }


def _image_check(upload):
    """ImageField در DRF (فایل خالی، طول نام، تصویربودن) + قواعد اسلاید (حجم، نوع، ابعاد)."""
    from PIL import Image
    if not upload.size:
        raise FieldError('فایل ارسال شده خالی است.')
    if len(upload.name) > 100:
        raise FieldError(f'نام این فایل باید حداکثر 100 کاراکتر باشد ({len(upload.name)} کاراکتر دارد).')
    try:
        img = Image.open(io.BytesIO(upload.content))
        img.verify()
    except Exception:
        raise FieldError('یک عکس معتبر آپلود کنید. فایلی که ارسال کردید عکس یا عکس خراب شده نیست')
    if upload.size > MAX_IMAGE_BYTES:
        raise FieldError('حجم تصویر نباید بیشتر از ۵ مگابایت باشد.')
    img = Image.open(io.BytesIO(upload.content))
    fmt, (w, h) = img.format, img.size
    if fmt not in ALLOWED_FORMATS:
        raise FieldError('فقط تصویر JPG، PNG یا WebP مجاز است.')
    if w < 400 or h < 150:
        raise FieldError('ابعاد تصویر خیلی کوچک است (حداقل ۴۰۰×۱۵۰ پیکسل).')


def _datetime_field(v: Validator, name):
    """DateTimeField (null مجاز): رشته‌ی ISO؛ بدون منطقه یعنی وقت تهران؛ ذخیره به UTC."""
    raw = v._raw(name)
    if raw is _MISSING:
        return
    if raw is None or (raw == '' and v.body.is_form):
        v.out[name] = None
        return
    try:
        if not isinstance(raw, str):
            raise ValueError
        dt = datetime.datetime.fromisoformat(raw.strip())
    except (ValueError, TypeError):
        v._error(name, DATETIME_ERROR)
        return
    from ..common import TEHRAN
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TEHRAN)
    v.out[name] = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _validate_slide(db: Session, body: Body, instance: Slide | None = None, partial=False):
    v = Validator(body, partial)
    v.char('title', required=False, allow_blank=True, max_length=120, default='')
    v.char('subtitle', required=False, allow_blank=True, max_length=300, default='')
    # تصویر دسکتاپ: nullناپذیر؛ تصویر موبایل: null یعنی پاک‌کردن
    if v._raw('image') is None and 'image' not in body.files:
        v._error('image', MSG_NULL)
    else:
        v.file('image', required=False, check=_image_check)
    if 'mobile_image' in body.data and body.data['mobile_image'] == '' and body.is_form:
        v.out['mobile_image'] = None
    else:
        v.file('mobile_image', required=False, check=_image_check)
    v.char('alt_text', required=False, allow_blank=True, max_length=200, default='')
    v.char('button_text', required=False, allow_blank=True, max_length=40, default='')

    def link_check(value):
        value = (value or '').strip()
        if value and not (value.startswith('/') and not value.startswith('//')) \
                and not value.lower().startswith(('http://', 'https://')):
            raise FieldError('لینک باید با /، http:// یا https:// شروع شود.')
        return value
    v.char('link_url', required=False, allow_blank=True, max_length=500, default='', check=link_check)
    vfields.boolean(v, 'open_new_tab', default=False)
    vfields.choice(v, 'text_position', SLIDE_POSITIONS, default='right')
    vfields.choice(v, 'text_color', SLIDE_COLORS, default='light')
    vfields.integer(v, 'overlay', minimum=0, maximum=32767, default=35)
    if 'overlay' in v.out and v.out['overlay'] > 80:
        v._error('overlay', 'تیرگی حداکثر ۸۰ درصد است.')
        v.out.pop('overlay')
    vfields.boolean(v, 'is_active', default=True)
    _datetime_field(v, 'start_at')
    _datetime_field(v, 'end_at')
    vfields.boolean(v, 'remove_image', default=False)
    out = v.finish()
    if instance is not None:
        out = {k: x for k, x in out.items() if k in body.data or k in body.files}
    # قواعد validate() سریالایزر (فقط اولین خطا)
    if instance is None and not out.get('image'):
        raise ApiError({'image': ['انتخاب تصویر الزامی است.']}, 400)
    start = out['start_at'] if 'start_at' in out else (instance.start_at if instance else None)
    end = out['end_at'] if 'end_at' in out else (instance.end_at if instance else None)
    if start and end and end <= start:
        raise ApiError({'end_at': ['پایان نمایش باید بعد از شروع باشد.']}, 400)
    if out.get('button_text') and not (out['link_url'] if 'link_url' in out else (instance.link_url if instance else '')):
        raise ApiError({'link_url': ['برای دکمه، لینک را هم وارد کنید.']}, 400)
    return out


def _slide_audit(request):
    return Audit(request, 'settings', 'اسلاید', label_func=lambda s: s.title or f'اسلاید {s.id}',
                 skip=('image', 'mobile_image'))


def _store_slide_image(upload):
    """ذخیره با نام تصادفی (مثل slide_image_path)؛ مسیر نسبی را برمی‌گرداند."""
    ext = os.path.splitext(upload.name)[1].lower()
    name = f'slides/{uuid.uuid4().hex}{ext}'
    from ..common import MEDIA_ROOT
    (MEDIA_ROOT / 'slides').mkdir(parents=True, exist_ok=True)
    (MEDIA_ROOT / name).write_bytes(upload.content)
    return name


@router.get('/slides/')
def slides_list(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    return [slide_out(request, s) for s in db.scalars(select(Slide).order_by(Slide.order, Slide.id))]


@router.post('/slides/')
def slides_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal = Depends(require_manager)):
    data = _validate_slide(db, body)
    data.pop('remove_image', None)
    last = db.scalars(select(Slide).order_by(Slide.order.desc())).first()
    data['order'] = (last.order + 1) if last else 0
    if 'image' in data:
        data['image'] = _store_slide_image(data['image'])
    if data.get('mobile_image') is not None:
        data['mobile_image'] = _store_slide_image(data['mobile_image'])
    s = Slide(**data)
    db.add(s)
    db.commit()
    _slide_audit(request).create(s, 'slide_create', 'افزودن اسلاید')
    return JSONResponse(slide_out(request, s), status_code=201)


# مسیرهای ثابت پیش از «/slides/{pk}/» ثبت می‌شوند
@router.post('/slides/reorder/')
def slides_reorder(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_manager)):
    """بدنه: {"ids": [3,1,2]} - ترتیب جدید همه‌ی اسلایدها."""
    ids = body.get('ids')
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
        return JSONResponse({'detail': 'فهرست شناسه‌ها نامعتبر است.'}, status_code=400)
    existing = set(db.scalars(select(Slide.id)))
    if set(ids) != existing or len(ids) != len(existing):
        return JSONResponse({'detail': 'فهرست باید شامل همه‌ی اسلایدها باشد؛ صفحه را تازه کنید.'}, status_code=400)
    for pos, sid in enumerate(ids):
        db.get(Slide, sid).order = pos
    db.commit()
    audit_mod.record(request, 'settings', 'slide_reorder', 'تغییر ترتیب اسلایدها', target_type='اسلاید')
    return {'ok': True}


@router.post('/slides/restore-departments/')
def slides_restore_departments(request: Request, db: Session = Depends(get_db),
                               p: Principal = Depends(require_manager)):
    """اسلایدهای دپارتمانیِ حذف‌شده را (انتهای لیست، فعال) دوباره می‌سازد."""
    have = set(db.scalars(select(Slide.dept_key).where(Slide.dept_key != '')))
    last = db.scalars(select(Slide).order_by(Slide.order.desc())).first()
    pos = (last.order + 1) if last else 0
    added = 0
    for key, name, _a, _b in DEPT_SLIDES:
        if key in have:
            continue
        db.add(Slide(title=name, dept_key=key, image='', order=pos + added, is_active=True, overlay=35))
        added += 1
    db.commit()
    if added:
        audit_mod.record(request, 'settings', 'slide_create', 'بازگردانی اسلایدهای دپارتمان‌ها',
                         target_type='اسلاید', changes=[{'field': 'تعداد', 'old': '', 'new': str(added)}])
    return {'added': added}


@router.get('/slides/reorder/')
@router.put('/slides/reorder/')
@router.patch('/slides/reorder/')
@router.delete('/slides/reorder/')
@router.get('/slides/restore-departments/')
@router.put('/slides/restore-departments/')
@router.patch('/slides/restore-departments/')
@router.delete('/slides/restore-departments/')
def slides_static_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)


@router.get('/slides/{pk}/')
def slides_get(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    return slide_out(request, _get_or_404(db, Slide, pk, 'Slide'))


@router.patch('/slides/{pk}/')
def slides_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal = Depends(require_manager)):
    s = _get_or_404(db, Slide, pk, 'Slide')
    audit = _slide_audit(request)
    audit.before(s)
    data = _validate_slide(db, body, instance=s, partial=True)
    old_files = {'image': s.image or None, 'mobile_image': s.mobile_image or None}
    remove = data.pop('remove_image', False)
    # «حذف تصویر» فقط برای اسلاید دپارتمان معنی دارد
    if remove and s.dept_key and 'image' not in data:
        data['image'] = None
    for key in ('image', 'mobile_image'):
        if key in data:
            value = data[key]
            data[key] = _store_slide_image(value) if value is not None else ('' if key == 'image' else None)
    for key, value in data.items():
        setattr(s, key, value)
    db.commit()
    for field, name in old_files.items():
        now_name = getattr(s, field)
        if name and (not now_name or now_name != name):
            delete_media(name)
    audit.update(db, s, 'slide_update', 'ویرایش اسلاید')
    return slide_out(request, s)


@router.delete('/slides/{pk}/')
def slides_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    s = _get_or_404(db, Slide, pk, 'Slide')
    audit = _slide_audit(request)
    audit.before(s)
    files = [f for f in (s.image, s.mobile_image) if f]
    db.delete(s)
    db.commit()
    for name in files:
        delete_media(name)
    audit.delete('slide_delete', 'حذف اسلاید')
    return Response(status_code=204)


@router.post('/slides/{pk}/duplicate/')
def slides_duplicate(pk: str, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require_manager)):
    from ..common import MEDIA_ROOT
    src = _get_or_404(db, Slide, pk, 'Slide')
    last = db.scalars(select(Slide).order_by(Slide.order.desc())).first()
    copy = Slide(
        title=(src.title + ' (کپی)')[:120], subtitle=src.subtitle, alt_text=src.alt_text,
        button_text=src.button_text, link_url=src.link_url, open_new_tab=src.open_new_tab,
        text_position=src.text_position, text_color=src.text_color, overlay=src.overlay,
        is_active=False, start_at=src.start_at, end_at=src.end_at, order=(last.order + 1) if last else 0,
        dept_key=src.dept_key, image='')
    for field in ('image', 'mobile_image'):
        name = getattr(src, field)
        if name:
            ext = os.path.splitext(name)[1].lower()
            new = f'slides/{uuid.uuid4().hex}{ext}'
            (MEDIA_ROOT / 'slides').mkdir(parents=True, exist_ok=True)
            (MEDIA_ROOT / new).write_bytes((MEDIA_ROOT / name).read_bytes())
            setattr(copy, field, new)
    db.add(copy)
    db.commit()
    audit_mod.record(request, 'settings', 'slide_create', 'کپی اسلاید', target_type='اسلاید', target_label=copy.title)
    return JSONResponse(slide_out(request, copy), status_code=201)


@router.put('/slides/{pk}/')
@router.post('/slides/{pk}/')
@router.get('/slides/{pk}/duplicate/')
@router.put('/slides/{pk}/duplicate/')
@router.patch('/slides/{pk}/duplicate/')
@router.delete('/slides/{pk}/duplicate/')
def slides_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)


# ===========================================================================
# تنظیمات اسلایدشو و اسلایدهای عمومی
# ===========================================================================
def slide_settings_out(s):
    return {'slide_autoplay': s.slide_autoplay, 'slide_interval': s.slide_interval, 'slide_effect': s.slide_effect,
            'slide_show_arrows': s.slide_show_arrows, 'slide_show_dots': s.slide_show_dots}


@router.get('/slideshow/settings/')
def slideshow_settings_get(db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    return slide_settings_out(site_settings(db))


@router.patch('/slideshow/settings/')
def slideshow_settings_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                             p: Principal = Depends(require_manager)):
    obj = site_settings(db)
    v = Validator(body, True)
    vfields.boolean(v, 'slide_autoplay', default=True)
    vfields.integer(v, 'slide_interval', minimum=0, maximum=32767, default=5)
    if 'slide_interval' in v.out and not (2 <= v.out['slide_interval'] <= 20):
        v._error('slide_interval', 'مدت نمایش باید بین ۲ تا ۲۰ ثانیه باشد.')
        v.out.pop('slide_interval')
    vfields.choice(v, 'slide_effect', ('slide', 'fade'), default='slide')
    vfields.boolean(v, 'slide_show_arrows', default=True)
    vfields.boolean(v, 'slide_show_dots', default=True)
    for key, value in v.finish().items():
        setattr(obj, key, value)
    db.commit()
    audit_mod.record(request, 'settings', 'slide_settings', 'تغییر تنظیمات اسلاید شو', target_type='تنظیمات')
    return slide_settings_out(obj)


@router.put('/slideshow/settings/')
@router.post('/slideshow/settings/')
@router.delete('/slideshow/settings/')
def slideshow_settings_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)


@router.get('/slideshow/public/')
def slideshow_public(request: Request, db: Session = Depends(get_db)):
    now = _now()
    rows = [s for s in db.scalars(select(Slide).where(Slide.is_active.is_(True)).order_by(Slide.order, Slide.id))
            if slide_status(s, now) == 'live']
    cfg = slide_settings_out(site_settings(db))
    data = {
        'settings': cfg,
        'slides': [{
            'id': s.id, 'title': s.title, 'subtitle': s.subtitle, 'image': media_url(request, s.image) if s.image else None,
            'mobile_image': media_url(request, s.mobile_image), 'alt': s.alt_text or s.title,
            'button_text': s.button_text, 'link_url': s.link_url, 'new_tab': s.open_new_tab,
            'position': s.text_position, 'color': s.text_color, 'overlay': s.overlay, 'dept': s.dept_key,
        } for s in rows],
    }
    return JSONResponse(data, headers={'Cache-Control': 'no-cache'})


# ===========================================================================
# قوانین و مقررات
# ===========================================================================
RULES_MAX_LEN = 30000


def _rules_out(s):
    # تا وقتی هیچ‌بار ویرایش نشده، متن پیش‌فرض نمایش داده می‌شود
    text = s.rules_text if s.rules_updated_at else DEFAULT_RULES
    return {'text': text, 'updated_at': _utc_iso(s.rules_updated_at), 'is_default': not s.rules_updated_at}


@router.get('/rules/')
def rules_get(db: Session = Depends(get_db), p: Principal | None = Depends(read_open_write_manager)):
    return _rules_out(site_settings(db))


@router.patch('/rules/')
def rules_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(read_open_write_manager)):
    text = body.get('text')
    if not isinstance(text, str):
        return JSONResponse({'detail': 'متن قوانین نامعتبر است.'}, status_code=400)
    text = text.replace('\r\n', '\n').strip()
    if len(text) > RULES_MAX_LEN:
        return JSONResponse({'detail': f'متن قوانین نباید بیشتر از {RULES_MAX_LEN} نویسه باشد.'}, status_code=400)
    obj = site_settings(db)
    obj.rules_text = text
    obj.rules_updated_at = _now()
    db.commit()
    audit_mod.record(request, 'settings', 'rules_update', 'ویرایش قوانین و مقررات', target_type='تنظیمات')
    return _rules_out(obj)


@router.put('/rules/')
@router.post('/rules/')
@router.delete('/rules/')
def rules_not_allowed(request: Request, p: Principal | None = Depends(read_open_write_manager)):
    return _not_allowed(request)


# ===========================================================================
# اطلاعیه‌ها
# ===========================================================================
def jalali_date_of(dt):
    """تاریخ ثبت به شمسی (به وقت تهران)، مثل 1405/07/16."""
    from ..common import TEHRAN
    d = dt.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN).date()
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f'{jy:04d}/{jm:02d}/{jd:02d}'


def announcement_out(a: Announcement):
    return {'id': a.id, 'title': a.title, 'text': a.text, 'branch': a.branch, 'date': jalali_date_of(a.created_at),
            'created_at': iso(a.created_at)}


def _announcement_audit(request):
    return Audit(request, 'settings', 'اطلاعیه', label_func=lambda a: a.title, branch_func=lambda a: a.branch)


def _validate_announcement(db: Session, body: Body, partial=False):
    v = Validator(body, partial)
    v.char('title', max_length=200)
    v.char('text', required=False, allow_blank=True, max_length=3000, default='')

    def branch_check(value):
        value = (value or '').strip()
        if not value:
            return ''
        name = canonical_branch_name(db, value)
        if not name:
            raise FieldError('شعبه‌ی انتخاب‌شده معتبر نیست.')
        return name
    v.char('branch', required=False, allow_blank=True, max_length=150, default='', check=branch_check)
    out = v.finish()
    return out


def _announcement_scope(db, p):
    """مسئول آموزش: فقط اطلاعیه‌های شعبه‌ی خودش؛ مدیر: همه."""
    rows = list(db.scalars(select(Announcement).order_by(Announcement.created_at.desc(), Announcement.id.desc())))
    scope = officer_scope(db, p)
    if scope is not None:
        rows = [a for a in rows if branch_allowed(scope, a.branch)]
    return rows


def _announcement_or_404(db, p, pk):
    a = _get_or_404(db, Announcement, pk, 'Announcement')
    if a.id not in {x.id for x in _announcement_scope(db, p)}:
        raise not_found('Announcement')
    return a


def _announcement_own_or_403(db, p, branch):
    if not branch_allowed(officer_scope(db, p), branch):
        raise forbidden('شما فقط اطلاعیه‌های شعبه‌ی خودتان را می‌توانید مدیریت کنید.')


@router.get('/announcements/')
def announcements_list(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return [announcement_out(a) for a in _announcement_scope(db, p)]


@router.post('/announcements/')
def announcements_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                         p: Principal = Depends(require_staff)):
    data = _validate_announcement(db, body)
    if officer_scope(db, p) is not None:
        data['branch'] = officer_choose_branch(db, p, data.get('branch'))     # مسئول: شعبه‌ی مجاز (پیش‌فرض: خودش)
    a = Announcement(**data)
    db.add(a)
    db.commit()
    _announcement_audit(request).create(a, 'announcement_create', 'افزودن اطلاعیه')
    return JSONResponse(announcement_out(a), status_code=201)


@router.get('/announcements/{pk}/')
def announcements_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return announcement_out(_announcement_or_404(db, p, pk))


@router.patch('/announcements/{pk}/')
def announcements_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                        p: Principal = Depends(require_staff)):
    a = _announcement_or_404(db, p, pk)
    audit = _announcement_audit(request)
    audit.before(a)
    data = {k: x for k, x in _validate_announcement(db, body, True).items() if k in body.data}
    _announcement_own_or_403(db, p, a.branch)
    if officer_scope(db, p) is not None:
        data['branch'] = officer_choose_branch(db, p, data.get('branch') or a.branch)
    for key, value in data.items():
        setattr(a, key, value)
    db.commit()
    audit.update(db, a, 'announcement_update', 'ویرایش اطلاعیه')
    return announcement_out(a)


@router.delete('/announcements/{pk}/')
def announcements_delete(pk: str, request: Request, db: Session = Depends(get_db),
                         p: Principal = Depends(require_staff)):
    a = _announcement_or_404(db, p, pk)
    audit = _announcement_audit(request)
    audit.before(a)
    _announcement_own_or_403(db, p, a.branch)
    db.delete(a)
    db.commit()
    audit.delete('announcement_delete', 'حذف اطلاعیه')
    return Response(status_code=204)


@router.put('/announcements/{pk}/')
@router.post('/announcements/{pk}/')
def announcements_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


@router.get('/announcements-public/')
def announcements_public(request: Request, db: Session = Depends(get_db)):
    """?branch=<نام شعبه> → اطلاعیه‌های همان شعبه + «همه‌ی شعب»؛ بدون branch فقط «همه‌ی شعب»."""
    branch = canonical_branch_name(db, request.query_params.get('branch', '')) or ''
    rows = db.scalars(select(Announcement).order_by(Announcement.created_at.desc(), Announcement.id.desc()))
    rows = [a for a in rows if a.branch == '' or (branch and a.branch == branch)][:50]
    return [{'id': a.id, 'title': a.title, 'text': a.text, 'date': jalali_date_of(a.created_at), 'branch': a.branch}
            for a in rows]


# ===========================================================================
# آمار داشبورد مدیر کل
# ===========================================================================
JALALI_MONTHS = ['فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
                 'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند']


@router.get('/dashboard-stats/')
def dashboard_stats(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    """مدیر کل: آمار ورود + شمار اعضا (ملی). مسئول آموزش: همان آمار ورود + نمودار ثبت‌نام «شعبه‌ی خودش»."""
    from ..common import TEHRAN
    logins = [AuditLog.category == 'auth', AuditLog.action == 'login_success', AuditLog.status == 'success']
    now_local = datetime.datetime.now(TEHRAN)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    def to_utc(dt):
        return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    start_today = to_utc(start_local)
    start_window = to_utc(start_local - datetime.timedelta(days=6))
    today = now_local.date()
    days = [today - datetime.timedelta(days=i) for i in range(6, -1, -1)]
    counts = {d: 0 for d in days}
    for ts in db.scalars(select(AuditLog.created_at).where(*logins, AuditLog.created_at >= start_window)):
        d = ts.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN).date()
        if d in counts:
            counts[d] += 1
    daily = []
    for d in days:
        jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
        daily.append({'label': f'{jd} {JALALI_MONTHS[jm - 1]}', 'count': counts[d]})
    out = {
        'logins_daily': daily,
        'logins_total': db.scalar(select(func.count(AuditLog.id)).where(*logins)) or 0,
        'logins_today': db.scalar(select(func.count(AuditLog.id)).where(*logins, AuditLog.created_at >= start_today)) or 0,
        'logins_7d': sum(counts.values()),
    }
    if staff_role(p) == ROLE_OFFICER:
        # مسئول آموزش: نمودار فقط برای شعبه‌ی خودش (و شعب اضافه‌ای که مدیر کل داده)؛ شمار اعضای کل کشور را نمی‌بیند
        from .classmgmt_reports import branch_enrollment_series
        mine = officer_branches(db, p)
        per_branch = [{'branch': b, **branch_enrollment_series(db, b)} for b in mine]
        out['branch_series'] = per_branch
        if per_branch:                      # سازگاری با فرانت قدیمی: همان شعبه‌ی خودش
            out['branch'] = per_branch[0]['branch']
            out['current_term_id'] = per_branch[0]['current_term_id']
            out['series'] = per_branch[0]['series']
        return out
    total_members = db.scalar(select(func.count(Member.id))) or 0
    enrolled = db.scalar(select(func.count(func.distinct(Enrollment.member_id)))) or 0
    out.update({
        'members_total': total_members,
        'members_enrolled': enrolled,
        'members_not_enrolled': max(total_members - enrolled, 0),
    })
    return out


@router.post('/dashboard-stats/')
@router.put('/dashboard-stats/')
@router.patch('/dashboard-stats/')
@router.delete('/dashboard-stats/')
def dashboard_stats_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)
