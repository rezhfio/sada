# -*- coding: utf-8 -*-
"""
بخش‌های دانش‌پژوه‌محور class_management جنگو:

  /api/classmgmt/classes/<id>/attendance/            حضور و غیاب آنلاین یک کلاس (GET/POST)
  /api/classmgmt/classes/<id>/attendance/sessions/   کنسل/جبرانی کردن جلسه‌ها (مدیر کل)
  /api/classmgmt/attendance/classes/                 کلاس‌های یک شعبه در یک دوره
  /api/classmgmt/notifications/send|sent/            ارسال و تاریخچه‌ی اعلان (کارکنان)
  /api/classmgmt/student/notifications/(read/)       اعلان‌های دانش‌پژوه
  /api/classmgmt/prereg/(options/)                   پیش‌ثبت‌نام دوره‌ی بعد
  /api/classmgmt/student/overview|profile/           پنل دانش‌پژوه
"""
import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from ..auth import Principal, current_principal
from ..ban_utils import jalali_str
from ..common import TEHRAN, ApiError, Body, read_body
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..enroll_snapshot import duration_hours_raw
from ..exam_state import class_exam_state
from ..member_profile import member_missing_fields
from ..models import (
    AcademicTerm, AttendanceMark, Branch, Class, Department, Employee, Enrollment, Lesson, Member, MemberBan,
    Notification, NotificationBatch, PlacementAttempt, PreRegistration, Seminar, SeminarEnrollment, User,
)
from ..permissions import (
    NOT_AUTH, canonical_branch_name, member_of, officer_branch_name, require_staff, same_branch, staff_role,
    teacher_employee,
)
from .. import section_access, term_access
from ..sections import require_perm
from ..utils import gregorian_to_jalali, today_jalali
from .classmgmt_classes import _is_membership_valid, _not_allowed

router = APIRouter(prefix='/api/classmgmt')

PASS_ABOVE = 74


def _login(p):
    """IsAuthenticated: کاربر واردنشده ← ۴۰۳ با پیام DRF."""
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    return p


def _detail(message, status):
    return JSONResponse({'detail': message}, status_code=status)


def _jalali_dt(dt):
    """زمان (UTC ذخیره‌شده) ← «1405/08/04 14:30» به وقت تهران."""
    d = dt.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN)
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f'{jy}/{jm:02d}/{jd:02d} {d.hour:02d}:{d.minute:02d}'


# ===========================================================================
# حضور و غیاب آنلاین
# ===========================================================================
def base_session_count(db: Session, cls: Class):
    """تعداد جلسات اصلیِ کلاس (قبل از کنسلی/جبرانی)؛ ۰ یعنی قابل تشخیص نیست."""
    lesson = db.get(Lesson, cls.lesson_id) if cls.lesson_id else None
    if lesson is not None and lesson.sessions:
        return int(lesson.sessions)
    days = len([d for d in (cls.day or '').split('،') if d.strip()])
    return days * 4


def session_columns(db: Session, cls: Class):
    """ستون‌های حضور و غیاب: کنسل‌شده‌ها حذف، برچسب‌ها پشت‌سرهم، جبرانی‌ها آخر (id همان شماره‌ی ثابتِ ذخیره‌شده)."""
    n = base_session_count(db, cls)
    cancelled = set(cls.cancelled_sessions or [])
    cols, k = [], 0
    for i in range(1, n + 1):
        if i in cancelled:
            continue
        k += 1
        cols.append({'id': i, 'label': f'جلسه {k}', 'makeup': False})
    for j in range(1, (cls.makeup_sessions or 0) + 1):
        cols.append({'id': n + j, 'label': 'جلسه جبرانی' if cls.makeup_sessions == 1 else f'جلسه جبرانی {j}',
                     'makeup': True})
    return cols


def valid_session_ids(db: Session, cls: Class):
    return {c['id'] for c in session_columns(db, cls)}


def session_count(db: Session, cls: Class):
    return len(session_columns(db, cls))


def _access(db: Session, p, cls: Class):
    """نقش کاربر نسبت به این کلاس: 'manager' | 'officer' | 'teacher' | None."""
    teacher = teacher_employee(p)
    scope = officer_scope(db, p)
    if staff_role(p) is not None and scope is None:
        return 'manager'
    if scope is not None and branch_allowed(scope, cls.branch):
        return 'officer'
    if teacher is not None and cls.teacher_id == teacher.id:
        return 'teacher'
    return None


def _load_class(db, p, pk):
    cls = db.get(Class, pk) if pk <= 2147483647 else None
    if cls is None:
        return None, None, _detail('کلاس پیدا نشد.', 404)
    role = _access(db, p, cls)
    if role is None:
        return None, None, _detail('شما به حضور و غیاب این کلاس دسترسی ندارید.', 403)
    # «دسترسی به بخش‌ها»: حضور و غیابِ این شعبه در این دوره خاموش شده است
    if not section_access.allowed_for_class(db, 'attendance', cls):
        return None, None, _detail(section_access.MESSAGES['attendance'], 403)
    return cls, role, None


@router.get('/classes/{pk:int}/attendance/')
def attendance_get(pk: int, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    cls, role, err = _load_class(db, p, pk)
    if err:
        return err
    columns = session_columns(db, cls)
    valid = {c['id'] for c in columns}
    enrollments = list(db.scalars(select(Enrollment).where(Enrollment.class_obj_id == cls.id).order_by(Enrollment.id)))
    marks = {}
    for m in db.scalars(select(AttendanceMark).where(AttendanceMark.enrollment_id.in_([e.id for e in enrollments]))):
        marks.setdefault(m.enrollment_id, []).append(m.session)
    students = []
    for e in enrollments:
        member = db.get(Member, e.member_id)
        user = db.get(User, member.user_id)
        students.append({
            'enrollment_id': e.id, 'name': f'{user.first_name} {user.last_name}'.strip(),
            'national_id': member.national_id, 'present': sorted(x for x in marks.get(e.id, []) if x in valid)})
    teacher = db.get(Employee, cls.teacher_id) if cls.teacher_id else None
    return {
        'class_id': cls.id, 'class_name': cls.name, 'branch': cls.branch,
        'department_name': db.get(Department, cls.department_id).name, 'teacher_name': teacher.name if teacher else '',
        'sessions': len(columns), 'sessions_base': base_session_count(db, cls), 'columns': columns,
        'students': students, 'role': role,
        'cancelled': ([{'id': i} for i in sorted(cls.cancelled_sessions or [])] if role == 'manager' else []),
        'makeup_count': cls.makeup_sessions or 0,
    }


@router.post('/classes/{pk:int}/attendance/')
def attendance_post(pk: int, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal | None = Depends(current_principal)):
    _login(p)
    cls, role, err = _load_class(db, p, pk)
    if err:
        return err
    valid_ids = valid_session_ids(db, cls)
    changes = body.get('changes')
    if not isinstance(changes, list) or len(changes) > 5000:
        return _detail('تغییرها نامعتبر است.', 400)
    valid = set(db.scalars(select(Enrollment.id).where(Enrollment.class_obj_id == cls.id)))
    clean = []
    for c in changes:
        try:
            e, sess, pres = int(c.get('enrollment')), int(c.get('session')), bool(c.get('present'))
        except (TypeError, ValueError, AttributeError):
            return _detail('تغییرها نامعتبر است.', 400)
        if e not in valid or sess not in valid_ids:
            return _detail('دانش‌پژوه یا شماره‌ی جلسه معتبر نیست.', 400)
        clean.append((e, sess, pres))
    for e, sess, pres in clean:
        existing = db.scalars(select(AttendanceMark).where(AttendanceMark.enrollment_id == e,
                                                           AttendanceMark.session == sess)).first()
        if pres:
            if existing is None:
                db.add(AttendanceMark(enrollment_id=e, session=sess, marked_by_id=p.user.id))
                db.flush()
        elif existing is not None:
            db.delete(existing)
            db.flush()
    db.commit()
    audit_mod.record(request, 'class', 'attendance_save',
                     f'ثبت حضور و غیاب آنلاین کلاس «{cls.name}» ({len(clean)} تغییر)',
                     target_type='حضور و غیاب آنلاین', target_label=cls.name, branch=cls.branch)
    return {'saved': len(clean)}


@router.post('/classes/{pk:int}/attendance/sessions/')
def attendance_sessions(pk: int, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                        p: Principal | None = Depends(current_principal)):
    """فقط مدیر کل: cancel/restore یک جلسه، add_makeup/remove_makeup."""
    _login(p)
    cls = db.get(Class, pk) if pk <= 2147483647 else None
    if cls is None:
        return _detail('کلاس پیدا نشد.', 404)
    if _access(db, p, cls) != 'manager':
        return _detail('فقط مدیر کل می‌تواند جلسه‌ها را کنسل یا جبرانی اضافه کند.', 403)
    action = body.get('action')
    n = base_session_count(db, cls)
    cancelled = set(cls.cancelled_sessions or [])
    if action in ('cancel', 'restore'):
        try:
            sess = int(body.get('session'))
        except (TypeError, ValueError):
            return _detail('شماره‌ی جلسه نامعتبر است.', 400)
        if not (1 <= sess <= n):
            return _detail('جلسه‌ی اصلی با این شماره وجود ندارد.', 400)
        if action == 'cancel':
            cancelled.add(sess)
        else:
            cancelled.discard(sess)
        cls.cancelled_sessions = sorted(cancelled)
        label = 'کنسل کردن' if action == 'cancel' else 'بازگرداندن'
    elif action == 'add_makeup':
        if cls.makeup_sessions >= 20:
            return _detail('حداکثر ۲۰ جلسه‌ی جبرانی مجاز است.', 400)
        cls.makeup_sessions += 1
        label = 'افزودن جلسه‌ی جبرانی'
    elif action == 'remove_makeup':
        if cls.makeup_sessions <= 0:
            return _detail('جلسه‌ی جبرانی‌ای وجود ندارد.', 400)
        # علامت‌های حضورِ آخرین جبرانی هم پاک می‌شود
        ids = select(Enrollment.id).where(Enrollment.class_obj_id == cls.id)
        db.execute(delete(AttendanceMark).where(AttendanceMark.enrollment_id.in_(ids),
                                                AttendanceMark.session == n + cls.makeup_sessions))
        cls.makeup_sessions -= 1
        label = 'حذف جلسه‌ی جبرانی'
    else:
        return _detail('عملیات نامعتبر است.', 400)
    db.commit()
    audit_mod.record(request, 'class', 'attendance_sessions', f'{label} در کلاس «{cls.name}»',
                     target_type='حضور و غیاب آنلاین', target_label=cls.name, branch=cls.branch)
    return {'sessions': session_count(db, cls)}


@router.get('/attendance/classes/')
def attendance_classes(request: Request, db: Session = Depends(get_db),
                       p: Principal | None = Depends(current_principal)):
    """?branch=&term=<id>: کلاس‌های یک شعبه در یک دوره (مدیر کل: شعبه لازم است؛ مسئول آموزش: شعبه‌ی خودش)."""
    _login(p)
    own = officer_choose_branch(db, p, request.query_params.get('branch'))
    if staff_role(p) is None:
        return _detail('دسترسی ندارید.', 403)
    q = request.query_params
    if own is not None:
        branch = canonical_branch_name(db, own) or own
    else:
        raw = (q.get('branch') or '').strip()
        branch = (canonical_branch_name(db, raw) if raw not in ('', 'national', 'ملی') else '') or ''
        if not branch:
            return _detail('گزارش حضور و غیاب آنلاین در حالت ملی وجود ندارد؛ یک شعبه را انتخاب کنید.', 400)
    rows = list(db.scalars(select(Class).where(Class.branch == branch)))
    term = q.get('term')
    if term and str(term).isdigit():
        rows = [c for c in rows if c.term_id == int(term)]
    depts = {d.id: d for d in db.scalars(select(Department))}
    emps = {e.id: e for e in db.scalars(select(Employee))}
    terms = {t.id: t for t in db.scalars(select(AcademicTerm))}
    counts = dict(db.execute(select(Enrollment.class_obj_id, func.count(Enrollment.id))
                             .where(Enrollment.class_obj_id.is_not(None)).group_by(Enrollment.class_obj_id)).all())
    rows.sort(key=lambda c: (depts[c.department_id].name, c.name))
    out = []
    for c in rows:
        t = terms.get(c.term_id) if c.term_id else None
        out.append({
            'id': c.id, 'name': c.name, 'department_name': depts[c.department_id].name,
            'teacher_name': emps[c.teacher_id].name if c.teacher_id else '', 'students': counts.get(c.id, 0),
            'sessions': session_count(db, c), 'term_label': (f'دوره {t.order:02d} - {t.year}' if t else '')})
    return out


@router.get('/classes/{pk:int}/attendance/sessions/')
@router.put('/classes/{pk:int}/attendance/sessions/')
@router.patch('/classes/{pk:int}/attendance/sessions/')
@router.delete('/classes/{pk:int}/attendance/sessions/')
@router.put('/classes/{pk:int}/attendance/')
@router.patch('/classes/{pk:int}/attendance/')
@router.delete('/classes/{pk:int}/attendance/')
@router.post('/attendance/classes/')
@router.put('/attendance/classes/')
@router.patch('/attendance/classes/')
@router.delete('/attendance/classes/')
def attendance_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    _login(p)
    return _not_allowed(request)


# ===========================================================================
# اعلان‌ها
# ===========================================================================
MAX_TITLE, MAX_TEXT = 200, 3000


def _sender_label(db, p):
    own = officer_branch_name(db, p)
    return f'شعبه {own}' if own else 'مدیر کل'


def _branch_variants(db: Session, name):
    """همه‌ی نگارش‌های ذخیره‌شده‌ی یک شعبه در Member.branch (اختلاف ی/ک و فاصله)."""
    values = set(db.scalars(select(Member.branch).distinct()))
    return [v for v in values if same_branch(v, name)] or [name]


@router.post('/notifications/send/')
def notification_send(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal = Depends(require_staff)):
    title = str(body.get('title') or '').strip()
    text = str(body.get('text') or '').strip()
    if not title or not text:
        return _detail('عنوان و متن اعلان را وارد کنید.', 400)
    if len(title) > MAX_TITLE or len(text) > MAX_TEXT:
        return _detail('عنوان یا متن اعلان بیش از حد طولانی است.', 400)

    own = officer_branch_name(db, p)          # None = مدیر کل
    scope = officer_scope(db, p)              # None = مدیر کل؛ مسئول: همه‌ی شعب مجازش
    audience = str(body.get('audience') or '').strip()
    needed = {'all': 'notices.all', 'branch': 'notices.all', 'class': 'notices.class', 'member': 'notices.member'}
    if audience in needed:
        require_perm(p, needed[audience])
    q = select(Member.id).order_by(Member.id)
    kind, class_name, label = 'manual', '', ''

    if audience == 'all':
        if scope is not None:
            q = q.where(Member.branch.in_([v for b in scope for v in _branch_variants(db, b)]))
            label = 'همه‌ی دانش‌پژوهان شعبه ' + '، '.join(scope)
        else:
            label = 'همه‌ی دانش‌پژوهان'
    elif audience == 'branch':
        branch = canonical_branch_name(db, str(body.get('branch') or '').strip())
        if not branch:
            return _detail('شعبه نامعتبر است.', 400)
        if not branch_allowed(scope, branch):
            return _detail('فقط می‌توانید به دانش‌پژوهان شعبه‌ی خودتان اعلان بفرستید.', 403)
        q = q.where(Member.branch.in_(_branch_variants(db, branch)))
        label = f'دانش‌پژوهان شعبه {branch}'
    elif audience == 'class':
        cls = None
        try:
            key = int(body.get('class'))
            cls = db.get(Class, key) if abs(key) <= 2147483647 else None
        except (TypeError, ValueError):
            pass
        if cls is None:
            return _detail('کلاس پیدا نشد.', 404)
        if not branch_allowed(scope, cls.branch):
            return _detail('فقط برای کلاس‌های شعبه‌ی خودتان می‌توانید اعلان بفرستید.', 403)
        q = q.where(Member.id.in_(select(Enrollment.member_id).where(Enrollment.class_obj_id == cls.id)))
        kind, class_name, label = 'class', cls.name, f'دانش‌پژوهان کلاس «{cls.name}»'
    elif audience == 'member':
        nid = str(body.get('national_id') or '').strip()
        m = db.scalars(select(Member).where(Member.national_id == nid)).first() if nid else None
        if m is None:
            return _detail('دانش‌پژوهی با این کد ملی پیدا نشد.', 404)
        if not branch_allowed(scope, m.branch):
            return _detail('این دانش‌پژوه جزو شعبه‌ی شما نیست.', 403)
        q = q.where(Member.id == m.id)
        u = db.get(User, m.user_id)
        label = f'دانش‌پژوه {u.first_name} {u.last_name}'.strip()
    else:
        return _detail('مخاطب اعلان را انتخاب کنید.', 400)

    ids = list(db.scalars(q))
    if not ids:
        return _detail('گیرنده‌ای برای این اعلان پیدا نشد.', 400)
    batch = NotificationBatch(title=title, text=text, audience=label, branch_scope=own or '',
                              created_by=_sender_label(db, p), recipients_count=len(ids))
    db.add(batch)
    db.flush()
    db.add_all([Notification(member_id=i, batch_id=batch.id, kind=kind, title=title, text=text, class_name=class_name)
                for i in ids])
    db.commit()
    audit_mod.record(request, 'class', 'notification_send', f'ارسال اعلان «{title}» به {label} ({len(ids)} نفر)',
                     target_type='اعلان', target_label=title)
    return JSONResponse({'id': batch.id, 'recipients': len(ids)}, status_code=201)


@router.get('/notifications/sent/')
def notification_sent(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    rows = db.scalars(select(NotificationBatch).order_by(NotificationBatch.created_at.desc(),
                                                         NotificationBatch.id.desc()))
    scope = officer_scope(db, p)
    out = []
    for b in rows:
        if scope is not None and not branch_allowed(scope, b.branch_scope):
            continue
        out.append({'id': b.id, 'title': b.title, 'text': b.text, 'audience': b.audience, 'created_by': b.created_by,
                    'recipients': b.recipients_count, 'created_at': _jalali_dt(b.created_at)})
        if len(out) >= 100:
            break
    return out


@router.put('/notifications/send/')
@router.patch('/notifications/send/')
@router.delete('/notifications/send/')
@router.get('/notifications/send/')
@router.post('/notifications/sent/')
@router.put('/notifications/sent/')
@router.patch('/notifications/sent/')
@router.delete('/notifications/sent/')
def notification_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)


def serialize_notification(n: Notification):
    return {'id': n.id, 'kind': n.kind, 'title': n.title, 'text': n.text, 'class_name': n.class_name,
            'is_read': n.is_read, 'date': _jalali_dt(n.created_at)}


@router.get('/student/notifications/')
def student_notifications(db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوه به این بخش دسترسی دارد.', 403)
    rows = list(db.scalars(select(Notification).where(Notification.member_id == member.id)
                           .order_by(Notification.created_at.desc(), Notification.id.desc())))
    return {'unread': len([n for n in rows if not n.is_read]), 'items': [serialize_notification(n) for n in rows[:100]]}


@router.post('/student/notifications/read/')
def student_notifications_read(body: Body = Depends(read_body), db: Session = Depends(get_db),
                               p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوه به این بخش دسترسی دارد.', 403)
    rows = list(db.scalars(select(Notification).where(Notification.member_id == member.id,
                                                      Notification.is_read.is_(False))))
    if not body.get('all'):
        ids = body.get('ids') or []
        if not isinstance(ids, list):
            return _detail('ids باید فهرست باشد.', 400)
        wanted = {i for i in ids if isinstance(i, int)}
        rows = [n for n in rows if n.id in wanted]
    for n in rows:
        n.is_read = True
    db.commit()
    unread = db.scalar(select(func.count(Notification.id)).where(Notification.member_id == member.id,
                                                                 Notification.is_read.is_(False))) or 0
    return {'unread': unread}


@router.put('/student/notifications/')
@router.patch('/student/notifications/')
@router.delete('/student/notifications/')
@router.post('/student/notifications/')
@router.get('/student/notifications/read/')
@router.put('/student/notifications/read/')
@router.patch('/student/notifications/read/')
@router.delete('/student/notifications/read/')
def student_notifications_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    _login(p)
    return _not_allowed(request)


# ===========================================================================
# پیش‌ثبت‌نام
# ===========================================================================
def _term_label(t: AcademicTerm):
    from ..utils import to_persian_digits
    return f'دوره {to_persian_digits(t.order)} سال {t.year}'


def target_term(db: Session):
    """دوره‌ی بعد از دوره‌ی جاری (None اگر در تقویم ثبت نشده)."""
    terms = term_access.all_terms(db)
    cur = term_access.current_term(terms)
    if not cur:
        return None
    idx = terms.index(cur)
    return terms[idx + 1] if idx + 1 < len(terms) else None


@router.get('/prereg/options/')
def prereg_options(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if not member:
        return _detail('فقط دانش‌پژوهان می‌توانند پیش‌ثبت‌نام کنند.', 403)
    t = target_term(db)
    branches = [{'name': b.name, 'province': b.province} for b in db.scalars(select(Branch).order_by(Branch.name))]
    provinces = sorted({b['province'] for b in branches if b['province']})
    data = {
        'term': {'id': t.id, 'label': _term_label(t)} if t else None,
        'provinces': provinces, 'branches': branches,
        'own': {'province': member.province or '', 'branch': member.branch or ''},
        'departments': [],
    }
    branch = (request.query_params.get('branch') or '').strip()
    if branch:
        depts = {d.id: d for d in db.scalars(select(Department))}
        lessons = [l for l in db.scalars(select(Lesson)) if l.branch == '' or same_branch(l.branch, branch)]
        lessons.sort(key=lambda l: (l.branch, depts[l.department_id].name, l.name, l.id))
        by_dept = {}
        for l in lessons:
            by_dept.setdefault(l.department_id, {'id': l.department_id, 'name': depts[l.department_id].name,
                                                 'class_type': l.class_type, 'lessons': []})['lessons'].append(
                {'id': l.id, 'name': l.name})
        data['departments'] = sorted(by_dept.values(), key=lambda d: d['name'])
    return data


@router.get('/prereg/')
def prereg_get(db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if not member:
        return _detail('فقط دانش‌پژوهان.', 403)
    t = target_term(db)
    rows = []
    if t:
        rows = db.scalars(select(PreRegistration).where(PreRegistration.member_id == member.id,
                                                        PreRegistration.term_id == t.id)
                          .order_by(PreRegistration.created_at.desc(), PreRegistration.id.desc()))
    items = [{'id': r.id, 'lesson': r.lesson_name, 'department': r.department_name, 'branch': r.branch,
              'province': r.province} for r in rows]
    return {'term': {'id': t.id, 'label': _term_label(t)} if t else None, 'items': items}


MAX_PREREG = 5       # سقف: هر دانش‌پژوه برای هر دوره حداکثر ۵ پیش‌ثبت‌نام


@router.post('/prereg/')
def prereg_post(body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if not member:
        return _detail('فقط دانش‌پژوهان.', 403)
    t = target_term(db)
    if not t:
        return _detail('تقویم دوره‌ی بعد هنوز ثبت نشده است؛ پیش‌ثبت‌نام فعلاً ممکن نیست.', 400)
    branch = str(body.get('branch') or '').strip()
    province = str(body.get('province') or '').strip()
    ids = body.get('lessons') or []
    if not branch or not isinstance(ids, list) or not ids:
        return _detail('شعبه و حداقل یک درس را انتخاب کنید.', 400)
    br = next((b for b in db.scalars(select(Branch).order_by(Branch.name)) if same_branch(b.name, branch)), None)
    if not br:
        return _detail('شعبه‌ی انتخاب‌شده معتبر نیست.', 400)
    wanted = {int(i) for i in ids if str(i).isdigit() and int(i) <= 2147483647}
    depts = {d.id: d for d in db.scalars(select(Department))}
    lessons = sorted((l for l in db.scalars(select(Lesson)) if l.id in wanted),
                     key=lambda l: (l.branch, depts[l.department_id].name, l.name, l.id))
    used = db.scalar(select(func.count(PreRegistration.id)).where(PreRegistration.member_id == member.id,
                                                                  PreRegistration.term_id == t.id)) or 0
    if used >= MAX_PREREG:
        return _detail(f'حداکثر {MAX_PREREG} پیش‌ثبت‌نام برای هر دوره مجاز است و سقف شما پر شده است.', 400)
    added = 0
    for l in lessons:
        if used + added >= MAX_PREREG:
            break
        dept_name = depts[l.department_id].name
        exists = db.scalars(select(PreRegistration.id).where(
            PreRegistration.member_id == member.id, PreRegistration.term_id == t.id,
            PreRegistration.lesson_name == l.name, PreRegistration.department_name == dept_name,
            PreRegistration.branch == br.name)).first()
        if exists is None:
            db.add(PreRegistration(member_id=member.id, term_id=t.id, lesson_name=l.name, department_name=dept_name,
                                   branch=br.name, lesson_id=l.id, province=br.province or province))
            db.flush()
            added += 1
    db.commit()
    return JSONResponse({'added': added}, status_code=201)


@router.delete('/prereg/')
def prereg_delete(request: Request, db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    pid = request.query_params.get('id', '')
    if member and pid.isdigit() and int(pid) <= 2147483647:
        db.execute(delete(PreRegistration).where(PreRegistration.id == int(pid),
                                                 PreRegistration.member_id == member.id))
        db.commit()
    return Response(status_code=204)


@router.put('/prereg/')
@router.patch('/prereg/')
@router.post('/prereg/options/')
@router.put('/prereg/options/')
@router.patch('/prereg/options/')
@router.delete('/prereg/options/')
def prereg_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    _login(p)
    return _not_allowed(request)


def prereg_report(db: Session, branch_names=None):
    """گزارش پیش‌ثبت‌نام به تفکیک «دوره‌ی هدف» (برای آنالیتیکس)؛ branch_names=None یعنی ملی (همه‌ی شعب)."""
    rows = list(db.scalars(select(PreRegistration)))
    if branch_names is not None:
        rows = [r for r in rows if r.branch in branch_names]
    terms = {t.id: t for t in db.scalars(select(AcademicTerm).where(AcademicTerm.id.in_({r.term_id for r in rows})))}
    periods = []
    for tid in sorted(terms, key=lambda i: (terms[i].year, terms[i].order)):
        sub = [r for r in rows if r.term_id == tid]
        by_dept, by_lesson = {}, {}
        for r in sub:
            by_dept.setdefault(r.department_name, set()).add(r.member_id)
            by_lesson.setdefault((r.department_name, r.lesson_name), set()).add(r.member_id)
        depts = sorted(((k, len(v)) for k, v in by_dept.items()), key=lambda x: (-x[1], x[0]))
        lessons = sorted(((k, len(v)) for k, v in by_lesson.items()), key=lambda x: (-x[1], x[0][1]))
        periods.append({
            'id': tid, 'label': _term_label(terms[tid]), 'total': len({r.member_id for r in sub}),
            'departments': [{'name': d or '—', 'count': c} for d, c in depts],
            'lessons': [{'department': k[0] or '—', 'lesson': k[1], 'count': c} for k, c in lessons]})
    t = target_term(db)
    default = t.id if t and t.id in terms else (periods[-1]['id'] if periods else None)
    return {'periods': periods, 'default': default, 'target': _term_label(t) if t else None}


# ===========================================================================
# پنل دانش‌پژوه
# ===========================================================================
EDITABLE = ('first_name', 'last_name', 'father_name', 'birth_date', 'phone')


def _fa_date(d):
    """تاریخ میلادی ← رشته‌ی شمسی (۱۴۰۵/۰۸/۰۴)؛ None اگر خالی باشد."""
    if not d:
        return None
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f'{jy}/{jm:02d}/{jd:02d}'


def _term_md(point):
    try:
        return f"{int(point['m']):02d}/{int(point['d']):02d}"
    except (TypeError, KeyError, ValueError):
        return None


def _status(e: Enrollment, term, today_key):
    """وضعیت ثبت‌نام: passed | failed_score | failed_absent | ongoing."""
    if e.absent:
        return 'failed_absent'
    if e.score is not None:
        return 'passed' if e.score > PASS_ABOVE else 'failed_score'
    if term is not None:
        try:
            end = (term.year, int(term.exam['end']['m']), int(term.exam['end']['d']))
            if today_key > end:
                return 'failed_absent'
        except (TypeError, KeyError, ValueError):
            pass
    return 'ongoing'


def _profile(db: Session, member: Member):
    u = db.get(User, member.user_id)
    ban = db.scalars(select(MemberBan).where(MemberBan.member_id == member.id)).first()
    return {
        'first_name': u.first_name, 'last_name': u.last_name, 'father_name': member.father_name,
        'birth_date': member.birth_date, 'national_id': member.national_id, 'membership_code': member.membership_code,
        'phone': member.phone, 'province': member.province, 'branch': member.branch,
        'joined_at': _fa_date(member.created_at.date()),
        'card_expires_at': _fa_date(member.card_expires_at), 'membership_valid': _is_membership_valid(member),
        'missing_fields': member_missing_fields(member, u),
        'banned': ban is not None,
        'ban_reason': ban.reason if ban else '',
        'ban_since': jalali_str(ban.banned_at.date()) if ban else '',
        'ban_until': jalali_str(ban.ends_at) if ban else '',
    }


@router.get('/student/overview/')
def student_overview(db: Session = Depends(get_db), p: Principal | None = Depends(current_principal)):
    _login(p)
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوه به این پنل دسترسی دارد.', 403)
    today_key = tuple(today_jalali())
    enrollments = list(db.scalars(select(Enrollment).where(Enrollment.member_id == member.id)
                                  .order_by(Enrollment.enrolled_at.desc(), Enrollment.id.desc())))
    marks = {}
    for m in db.scalars(select(AttendanceMark).where(AttendanceMark.enrollment_id.in_([e.id for e in enrollments]))):
        marks.setdefault(m.enrollment_id, set()).add(m.session)

    terms_all = term_access.all_terms(db)
    cur_term = term_access.current_term(terms_all)
    cur_term_id = cur_term.id if cur_term else None
    terms = {t.id: t for t in terms_all}
    depts = {d.id: d for d in db.scalars(select(Department))}
    emps = {e.id: e for e in db.scalars(select(Employee))}
    lessons = {l.id: l for l in db.scalars(select(Lesson))}
    current, upcoming, history = [], [], []
    for e in enrollments:
        c = db.get(Class, e.class_obj_id) if e.class_obj_id else None
        if c is None:        # کلاس حذف‌شده: نمایش داده نمی‌شود
            continue
        term = terms.get(c.term_id) if c.term_id else None
        lesson = lessons.get(c.lesson_id) if c.lesson_id else None
        st = _status(e, term, today_key)
        teacher = emps.get(c.teacher_id) if c.teacher_id else None

        def span(key, edge):
            point = (getattr(term, key) or {}).get(edge) if term else None
            md = _term_md(point) if point is not None else None
            return f'{term.year}/{md}' if term and md else None
        row = {
            'enrollment_id': e.id, 'class_id': c.id, 'class_name': c.name, 'department_name': depts[c.department_id].name,
            'branch': c.branch, 'class_type': c.class_type, 'teacher_name': teacher.name if teacher else '',
            'term_label': f'دوره {term.order:02d} - {term.year}' if term else '',
            'term_order': term.order if term else None, 'term_year': term.year if term else None,
            'day': c.day, 'start_time': c.start_time, 'end_time': c.entry_time,
            'class_start': span('classes', 'start'), 'class_end': span('classes', 'end'),
            'exam_start': span('exam', 'start'), 'exam_end': span('exam', 'end'),
            'hours': duration_hours_raw(c), 'has_online_exam': c.has_online_exam,
            'score': e.score, 'practical_score': e.practical_score, 'exam_score': e.exam_score,
            'absent': e.absent, 'status': st, 'enrolled_at': _fa_date(e.enrolled_at.date()),
            'can_certificate': st == 'passed' and not (lesson is not None and lesson.no_certificate),
        }
        valid = valid_session_ids(db, c)   # جلسه‌های کنسل‌شده حساب نمی‌شوند؛ جبرانی‌ها حساب می‌شوند
        mine = {x for x in marks.get(e.id, ()) if x in valid}
        row['attendance'] = {'sessions': session_count(db, c), 'present': len(mine), 'present_sessions': sorted(mine)}
        if c.has_online_exam and st == 'ongoing':
            ex_state, ex_start, ex_end, _attempt = class_exam_state(db, e)
            row['exam'] = {'state': ex_state, 'start': ex_start, 'end': ex_end}
        if st == 'ongoing':
            # «کلاس‌های جاری» فقط ترمِ جاری‌اند؛ ثبت‌نام‌های ترم‌های بعدی جدا نشان داده می‌شوند
            (current if (term is None or term.id == cur_term_id) else upcoming).append(row)
        else:
            history.append(row)

    attempts = [a for a in db.scalars(select(PlacementAttempt).where(
        PlacementAttempt.member_id == member.id, PlacementAttempt.kind.in_(['placement', 'free']),
        PlacementAttempt.status != 'in_progress')) ]
    attempts.sort(key=lambda a: (a.finished_at is not None, a.finished_at or datetime.datetime.min, a.id), reverse=True)
    exams = [{
        'id': a.id, 'kind': a.kind, 'lesson_name': a.lesson_name, 'department_name': a.department_name,
        'branch': a.branch, 'status': a.status, 'score': a.score,
        'date': _fa_date(a.finished_at.date()) if a.finished_at else None} for a in attempts]

    seminars = []
    sems = {s.id: s for s in db.scalars(select(Seminar))}
    for se in db.scalars(select(SeminarEnrollment).where(SeminarEnrollment.member_id == member.id,
                                                         SeminarEnrollment.seminar_id.is_not(None))
                         .order_by(SeminarEnrollment.enrolled_at.desc(), SeminarEnrollment.id.desc())):
        s = sems[se.seminar_id]
        t = terms.get(s.term_id) if s.term_id else None
        seminars.append({'name': s.name, 'branch': s.branch, 'class_type': s.class_type,
                         'term_label': f'دوره {t.order:02d} - {t.year}' if t else '',
                         'enrolled_at': _fa_date(se.enrolled_at.date())})

    scored = [r['score'] for r in history if r['score'] is not None]
    passed = [r for r in history if r['status'] == 'passed']
    stats = {
        'current_count': len(current), 'passed_count': len(passed),
        'failed_count': len([r for r in history if r['status'] != 'passed']),
        'hours': round(sum((r['hours'] or 0) for r in passed)),
        'average_score': round(sum(scored) / len(scored), 1) if scored else None,
        'free_passed': len([x for x in exams if x['kind'] == 'free' and x['status'] == 'passed']),
        'placement_passed': len([x for x in exams if x['kind'] == 'placement' and x['status'] == 'passed']),
    }
    unread = db.scalar(select(func.count(Notification.id)).where(Notification.member_id == member.id,
                                                                 Notification.is_read.is_(False))) or 0
    return {'profile': _profile(db, member), 'stats': stats, 'current': current, 'history': history,
            'exams': exams, 'seminars': seminars, 'upcoming': upcoming, 'unread_notifications': unread}


@router.patch('/student/profile/')
def student_profile_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                          p: Principal | None = Depends(current_principal)):
    from .members import _validate_member_update
    _login(p)
    member = member_of(p)
    if member is None:
        return _detail('فقط دانش‌پژوه می‌تواند اطلاعات خودش را ویرایش کند.', 403)
    member = db.get(Member, member.id)      # نسخه‌ی متصل به نشستِ همین درخواست (برای ذخیره)
    data = {k: v for k, v in body.data.items() if k in EDITABLE}
    if not data:
        return _detail('هیچ فیلد قابل‌ویرایشی ارسال نشد.', 400)
    # موبایل یکی از دو «گذرواژه»ی ورود است؛ تغییرش فقط با تأیید گذرواژه‌ی فعلی ممکن است
    if 'phone' in data and (data['phone'] or '') != (member.phone or ''):
        cred = str(body.get('current_password') or '').strip()
        if not cred or cred not in (member.membership_code, member.phone):
            return JSONResponse({'phone': ['برای تغییر شماره موبایل، کد عضویت یا موبایل فعلی خود را درست وارد کنید.']},
                                status_code=400)
    before = _profile(db, member)
    clean = _validate_member_update(db, member, Body(data, {}))
    user = db.get(User, member.user_id)
    if 'first_name' in clean:
        user.first_name = clean.pop('first_name')
    if 'last_name' in clean:
        user.last_name = clean.pop('last_name')
    for field, value in clean.items():
        setattr(member, field, value)
    db.commit()
    db.refresh(member)
    # در جنگو شیء کاربرِ درخواست همین شیءِ ویرایش‌شده است؛ نام انجام‌دهنده‌ی لاگ نامِ تازه می‌شود
    try:
        p.user.first_name, p.user.last_name = user.first_name, user.last_name
    except Exception:
        pass
    after = _profile(db, member)
    changed = [k for k in EDITABLE if before.get(k) != after.get(k)]
    if changed:
        labels = {'first_name': 'نام', 'last_name': 'نام خانوادگی', 'father_name': 'نام پدر',
                  'birth_date': 'تاریخ تولد', 'phone': 'شماره موبایل'}
        full = f'{user.first_name} {user.last_name}'.strip()
        audit_mod.record(request, 'member', 'member_self_update',
                         'ویرایش اطلاعات توسط خود دانش‌پژوه: ' + '، '.join(labels[k] for k in changed),
                         target_type='دانش‌پژوه', target_label=f'{full or user.username} ({member.national_id})',
                         branch=member.branch)
    return {'profile': after, 'changed': changed}


@router.get('/student/profile/')
@router.post('/student/overview/')
@router.put('/student/overview/')
@router.patch('/student/overview/')
@router.delete('/student/overview/')
@router.post('/student/profile/')
@router.put('/student/profile/')
@router.delete('/student/profile/')
def student_not_allowed(request: Request, p: Principal | None = Depends(current_principal)):
    _login(p)
    return _not_allowed(request)
