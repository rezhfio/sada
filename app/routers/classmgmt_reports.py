# -*- coding: utf-8 -*-
"""
گزارش‌های پنل مدیر کل (analytics.py و general_report.py جنگو):

  GET  /api/classmgmt/analytics/?branch=&term=   آنالیتیکس
  GET  /api/classmgmt/general-report/            گزینه‌های فیلتر گزارش کلی
  POST /api/classmgmt/general-report/            اجرای گزارش کلی
فقط «مدیر کل».
"""
import datetime
from collections import defaultdict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..auth import Principal
from ..common import TEHRAN, Body, read_body
from ..db import get_db
from ..models import (
    AcademicTerm, AttendanceMark, Branch, Class, Department, Employee, Enrollment, Feedback, Lesson, Member,
    MemberBan, Seminar, SeminarEnrollment, TeacherApplicant, User,
)
from ..permissions import (
    branch_allowed, canonical_branch_name, officer_branch_name, officer_choose_branch, officer_scope, require_manager,
    same_branch,
)
from ..utils import gregorian_to_jalali, jalali_to_gregorian
from .calendar import term_code
from .classmgmt_classes import _not_allowed
from .classmgmt_student import session_count, valid_session_ids

router = APIRouter(prefix='/api/classmgmt')

PASS_MIN_SCORE = 75
JALALI_MONTHS = ['فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
                 'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند']


def _term_label(term):
    return f'دوره {term.order:02d} - {term.year}'


def _term_dict(term):
    return {'id': term.id, 'label': _term_label(term), 'year': term.year, 'order': term.order}


def _per_capita(db: Session, term, branches):
    """
    سرانه‌ی آموزشی دوره (از امور مالی). تا وقتی بخش مالی منتقل نشده None برمی‌گردد؛
    بعد از انتقال، تابع per_capita_summary همین‌جا صدا زده می‌شود.
    """
    try:
        from ..finance_calc import per_capita_summary
    except ImportError:
        return None
    return per_capita_summary(db, term, branches)


def branch_values(db: Session, model, branch_name, column='branch'):
    """مقادیر متمایزِ یک فیلد شعبه که (با اختلاف نگارشی) همان شعبه‌ی branch_name هستند."""
    col = getattr(model, column)
    return [v for v in db.scalars(select(col).distinct()) if same_branch(v, branch_name)]


def _today_tehran():
    return datetime.datetime.now(TEHRAN).date()


def _current_term(terms):
    """دوره‌ای که امروز (شمسی) در بازه‌ی کلاس‌هایش است؛ وگرنه آخرین دوره‌ی شروع‌شده؛ وگرنه آخرین دوره."""
    if not terms:
        return None
    today = _today_tehran()
    jy, jm, jd = gregorian_to_jalali(today.year, today.month, today.day)
    now_key = (jy, jm, jd)

    def key(point):
        return (point['m'], point['d'])

    started = []
    for t in terms:
        try:
            s, e = t.classes['start'], t.classes['end']
        except (TypeError, KeyError):
            continue
        if t.year == jy and key(s) <= (jm, jd) <= key(e):
            return t
        if (t.year, key(s)[0], key(s)[1]) <= now_key:
            started.append(t)
    return started[-1] if started else terms[-1]


def _term_range(term):
    """بازه‌ی میلادیِ یک دوره: از شروع کلاس‌ها تا پایان آزمون‌ها (یا پایان کلاس‌ها)؛ ناقص ← None."""
    try:
        s = term.classes['start']
        e = (term.exam or {}).get('end') or term.classes['end']
        y1, y2 = term.year, term.year
        if (int(e['m']), int(e['d'])) < (int(s['m']), int(s['d'])):
            y2 += 1
        start = jalali_to_gregorian(y1, int(s['m']), int(s['d']))
        end = jalali_to_gregorian(y2, int(e['m']), int(e['d']))
        return datetime.date(*start), datetime.date(*end)
    except (TypeError, KeyError, ValueError):
        return None


def _tehran_to_naive_utc(dt: datetime.datetime):
    return dt.replace(tzinfo=TEHRAN).astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _attendance_stats(db: Session, enrs):
    """
    حضور و غیاب آنلاین ثبت‌نام‌های دوره (هر ثبت‌نام یک نفر-کلاس):
    full = همه‌ی جلسه‌ها · over_half = بیش از نصف · half_or_less = حداکثر نصف (حداقل یک) · none = هیچ
    """
    marks_raw = {}
    ids = [e.id for e in enrs]
    if ids:
        for eid, sess in db.execute(select(AttendanceMark.enrollment_id, AttendanceMark.session)
                                    .where(AttendanceMark.enrollment_id.in_(ids))):
            marks_raw.setdefault(eid, set()).add(sess)
    sessions_of, valid_of = {}, {}
    out = {'full': 0, 'over_half': 0, 'half_or_less': 0, 'none': 0}
    unknown = 0
    for e in enrs:
        c = db.get(Class, e.class_obj_id) if e.class_obj_id else None
        if c is None:
            continue
        if c.id not in sessions_of:
            sessions_of[c.id] = session_count(db, c)
            valid_of[c.id] = valid_session_ids(db, c)
        total = sessions_of[c.id]
        if total <= 0:
            unknown += 1
            continue
        present = len(marks_raw.get(e.id, set()) & valid_of[c.id])
        if present == 0:
            out['none'] += 1
        elif present >= total:
            out['full'] += 1
        elif present * 2 > total:
            out['over_half'] += 1
        else:
            out['half_or_less'] += 1
    out['total'] = sum(out.values())
    out['unknown'] = unknown
    return out


def branch_enrollment_series(db: Session, branch: str):
    """
    روند ثبت‌نام در دوره‌ها برای «یک شعبه» (نمودار بالای داشبورد مسئول آموزش).
    همان بازه‌ی دوره‌ها و همان قاعده‌ی شمارش نمودار بخش گزارشات (analytics) است، ولی بدون نیاز به
    مجوز «reports.analytics»؛ چون فقط عدد ثبت‌نام‌های شعبه‌ی خودِ مسئول را برمی‌گرداند.
    خروجی: {'current_term_id': ..., 'series': [{term_id, label, short, year, enrollments}]}
    """
    terms = sorted(db.scalars(select(AcademicTerm)), key=lambda t: (t.year, t.order, t.id))
    real_now = _current_term(terms)
    ci = terms.index(real_now) if real_now in terms else len(terms) - 1
    window = terms[max(0, ci - 6): ci + 2]
    multi_year = len({t.year for t in terms}) > 1

    cb = branch_values(db, Class, branch)
    lb = branch_values(db, Lesson, branch)
    scope = or_(Class.branch.in_(cb), and_(Enrollment.class_obj_id.is_(None), Lesson.branch.in_(lb)))

    series = []
    for t in window:
        n = db.scalar(
            select(func.count(Enrollment.id)).select_from(Enrollment)
            .outerjoin(Class, Class.id == Enrollment.class_obj_id)
            .outerjoin(Lesson, Lesson.id == Enrollment.lesson_id)
            .where(scope, Class.term_id == t.id)
        ) or 0
        series.append({'term_id': t.id, 'label': _term_label(t), 'year': t.year, 'enrollments': n,
                       'short': (f'{t.year % 100:02d}/{t.order:02d}' if multi_year else f'{t.order:02d}')})
    return {'current_term_id': real_now.id if real_now else None, 'series': series}


@router.get('/analytics/')
def analytics(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    raw_branch = (request.query_params.get('branch') or '').strip()
    own = officer_choose_branch(db, p, raw_branch)     # مسئول آموزش فقط آمار شعب مجاز خودش را می‌بیند
    if own:
        raw_branch = own
    national = raw_branch in ('', 'national', 'ملی')
    branch = ''
    if not national:
        branch = canonical_branch_name(db, raw_branch)
        if not branch:
            return JSONResponse({'detail': 'شعبه‌ی انتخاب‌شده معتبر نیست.'}, status_code=400)

    # ---------- دوره‌ها ----------
    terms = sorted(db.scalars(select(AcademicTerm)), key=lambda t: (t.year, t.order, t.id))
    term = None
    term_param = request.query_params.get('term')
    if term_param and str(term_param).isdigit():
        term = next((t for t in terms if t.id == int(term_param)), None)
    term = term or _current_term(terms)
    idx = terms.index(term) if term in terms else -1
    prev_term = terms[idx - 1] if idx > 0 else None

    # ---------- دامنه‌ی شعبه ----------
    enr_scope = []          # شرط‌های ثبت‌نام (Enrollment ⟕ Class ⟕ Lesson)
    class_scope, sem_scope, member_scope, emp_scope, app_scope, fb_scope = [], [], [], [], [], []
    if not national:
        cb = branch_values(db, Class, branch)
        lb = branch_values(db, Lesson, branch)
        enr_scope = [or_(Class.branch.in_(cb), and_(Enrollment.class_obj_id.is_(None), Lesson.branch.in_(lb)))]
        class_scope = [Class.branch.in_(cb)]
        sem_scope = [Seminar.branch.in_(branch_values(db, Seminar, branch))]
        member_scope = [Member.branch.in_(branch_values(db, Member, branch))]
        emp_scope = [Employee.branch.in_(branch_values(db, Employee, branch))]
        app_scope = [TeacherApplicant.branch.in_(branch_values(db, TeacherApplicant, branch))]
        fb_scope = [Feedback.branch.in_(branch_values(db, Feedback, branch))]

    real_now = _current_term(terms)
    ci = terms.index(real_now) if real_now in terms else (idx if idx >= 0 else len(terms) - 1)
    window = terms[max(0, ci - 6): ci + 2]
    multi_year = len({t.year for t in terms}) > 1

    def enr_select(*cols):
        """ثبت‌نام‌های دامنه‌ی شعبه (با پیوندِ بیرونی به کلاس و درس)."""
        return select(*cols).select_from(Enrollment) \
            .outerjoin(Class, Class.id == Enrollment.class_obj_id) \
            .outerjoin(Lesson, Lesson.id == Enrollment.lesson_id).where(*enr_scope)

    def enroll_stats(t):
        base = [Class.term_id == t.id]

        def cnt(*conds):
            return db.scalar(enr_select(func.count(Enrollment.id)).where(*base, *conds)) or 0

        passed = cnt(Enrollment.absent.is_(False), Enrollment.score >= PASS_MIN_SCORE)
        absent = cnt(Enrollment.absent.is_(True))
        failed_low = cnt(Enrollment.absent.is_(False), Enrollment.score.is_not(None), Enrollment.score < PASS_MIN_SCORE)
        return {
            'enrollments': cnt(),
            'students': db.scalar(enr_select(func.count(func.distinct(Enrollment.member_id))).where(*base)) or 0,
            'classes': db.scalar(select(func.count(Class.id)).where(*class_scope, Class.term_id == t.id)) or 0,
            'passed': passed, 'failed': failed_low + absent, 'failed_low': failed_low, 'absent': absent,
            'pending': cnt(Enrollment.absent.is_(False), Enrollment.score.is_(None)),
        }

    series = []
    for t in window:
        st = enroll_stats(t)
        series.append({'term_id': t.id, 'label': _term_label(t),
                       'short': (f'{t.year % 100:02d}/{t.order:02d}' if multi_year else f'{t.order:02d}'),
                       'year': t.year, **st})
    cur = next((s for s in series if term and s['term_id'] == term.id), None)
    if cur is None and term is not None:
        cur = {'term_id': term.id, 'label': _term_label(term), **enroll_stats(term)}
    cur = cur or {}
    prv = next((s for s in series if prev_term and s['term_id'] == prev_term.id), None)
    if prev_term is not None and prv is None:
        prv = {**enroll_stats(prev_term)}

    # ---------- جزئیات دوره‌ی انتخاب‌شده ----------
    if term:
        enr_term = [Class.term_id == term.id]
        enrs = list(db.scalars(enr_select(Enrollment).where(*enr_term).order_by(Enrollment.id)))
        cls_rows = list(db.scalars(select(Class).where(*class_scope, Class.term_id == term.id)))
        sem_ids = list(db.scalars(select(Seminar.id).where(*sem_scope, Seminar.term_id == term.id)))
    else:
        enrs, cls_rows, sem_ids = [], [], []

    capacity = sum(c.capacity or 0 for c in cls_rows)
    classes_by_id = {c.id: c for c in cls_rows}
    # کلاسِ ثبت‌نام‌ها (ممکن است در دامنه‌ی cls_rows نباشد، مثلاً شعبه‌ی متفاوتِ درس)
    for e in enrs:
        if e.class_obj_id not in classes_by_id and e.class_obj_id:
            classes_by_id[e.class_obj_id] = db.get(Class, e.class_obj_id)
    dept_names = {d.id: d.name for d in db.scalars(select(Department))}
    by_dept_count = defaultdict(int)
    enr_type_count = defaultdict(int)
    for e in enrs:
        c = classes_by_id.get(e.class_obj_id)
        by_dept_count[dept_names.get(c.department_id) if c else None] += 1
        enr_type_count[c.class_type if c else None] += 1
    by_dept = sorted(by_dept_count.items(), key=lambda kv: (-kv[1], kv[0] or ''))[:8]
    type_count = defaultdict(int)
    for c in cls_rows:
        type_count[c.class_type] += 1
    by_type = sorted(type_count.items(), key=lambda kv: (-kv[1], kv[0] or ''))
    enr_by_type = sorted(enr_type_count.items(), key=lambda kv: (-kv[1], kv[0] or ''))
    # نوع ثبت‌نام: حضوری / مجازی (از کلاس‌ها) و سمینار (از ثبت‌نام سمینارهای همین دوره و شعبه)
    seminar_enr = (db.scalar(select(func.count(SeminarEnrollment.id)).where(
        SeminarEnrollment.seminar_id.in_(sem_ids))) or 0) if sem_ids else 0
    reg_types = [{'type': 'حضوری', 'count': enr_type_count.get('حضوری', 0)},
                 {'type': 'مجازی', 'count': enr_type_count.get('مجازی', 0)},
                 {'type': 'سمینار', 'count': seminar_enr}]
    scored = [e for e in enrs if not e.absent and e.score is not None]
    exam_classes = sum(1 for c in cls_rows if c.has_online_exam)
    score_sum = sum(e.score for e in scored)
    avg_score = round(score_sum / len(scored), 1) if score_sum and scored else None

    # ---------- دانش‌پژوهان، مدرسین ----------
    members_total = db.scalar(select(func.count(Member.id)).where(*member_scope)) or 0
    members_banned = db.scalar(select(func.count(Member.id)).join(MemberBan, MemberBan.member_id == Member.id)
                               .where(*member_scope)) or 0
    enrolled_ever = db.scalar(enr_select(func.count(func.distinct(Enrollment.member_id)))) or 0
    teachers_total = db.scalar(select(func.count(Employee.id)).where(*emp_scope, Employee.role == 'مدرس')) or 0
    active_teachers = len({c.teacher_id for c in cls_rows if c.teacher_id is not None})

    # ---------- انتقادات و پیشنهادات ----------
    fb_conds = [*fb_scope, Feedback.kind != 'support']
    rng = _term_range(term) if term else None
    if rng:
        lo = _tehran_to_naive_utc(datetime.datetime.combine(rng[0], datetime.time.min))
        hi = _tehran_to_naive_utc(datetime.datetime.combine(rng[1], datetime.time.max))
        fb_conds += [Feedback.created_at >= lo, Feedback.created_at <= hi]
    today = _today_tehran()
    jy, jm, _ = gregorian_to_jalali(today.year, today.month, today.day)
    months = []
    if rng:
        (y1, m1, _d1) = gregorian_to_jalali(rng[0].year, rng[0].month, rng[0].day)
        (y2, m2, _d2) = gregorian_to_jalali(rng[1].year, rng[1].month, rng[1].day)
        y, m = y1, m1
        while (y, m) <= (y2, m2) and len(months) < 12:
            months.append((y, m))
            m += 1
            if m == 13:
                m, y = 1, y + 1
    if not months:
        y, m = jy, jm
        for _i in range(6):
            months.append((y, m))
            m -= 1
            if m == 0:
                m, y = 12, y - 1
        months.reverse()
    buckets = {k: {'complaint': 0, 'suggestion': 0} for k in months}
    since = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(days=800)
    for created, kind in db.execute(select(Feedback.created_at, Feedback.kind).where(*fb_conds, Feedback.created_at >= since)):
        d = created.replace(tzinfo=datetime.timezone.utc).astimezone(TEHRAN).date()
        jyy, jmm, _jd = gregorian_to_jalali(d.year, d.month, d.day)
        if (jyy, jmm) in buckets and kind in buckets[(jyy, jmm)]:
            buckets[(jyy, jmm)][kind] += 1
    monthly = [{'label': JALALI_MONTHS[mm - 1], 'complaint': buckets[(yy, mm)]['complaint'],
                'suggestion': buckets[(yy, mm)]['suggestion']} for (yy, mm) in months]

    def fb_count(*conds):
        return db.scalar(select(func.count(Feedback.id)).where(*fb_conds, *conds)) or 0

    fb_total = fb_count()
    fb_answered = fb_count(Feedback.status == 'answered')

    attendance = None if national else _attendance_stats(db, enrs)
    has_data = bool(cur.get('enrollments') or cur.get('classes'))

    return {
        'has_data': has_data,
        'attendance': attendance,
        'per_capita': _per_capita(db, term, None if national else [branch]) if term else None,
        'scope': {'national': national, 'branch': branch,
                  'label': 'ملی (همه‌ی شعب)' if national else f'شعبه‌ی {branch}'},
        'terms': [_term_dict(t) for t in terms],
        'term': _term_dict(term) if term else None,
        'prev_term': _term_dict(prev_term) if prev_term else None,
        'current': cur,
        'previous': prv,
        'series': series,
        'details': {
            'capacity': capacity,
            'fill_rate': round(cur.get('enrollments', 0) * 100 / capacity) if capacity else None,
            'exam_classes': exam_classes,
            'scored': len(scored),
            'avg_score': avg_score,
            'seminars': len(sem_ids),
            'seminar_enrollments': (db.scalar(select(func.count(SeminarEnrollment.id)).where(
                SeminarEnrollment.seminar_id.in_(sem_ids))) or 0) if sem_ids else 0,
            'by_department': [{'name': n or '—', 'count': c} for n, c in by_dept],
            'classes_by_type': [{'type': t, 'count': c} for t, c in by_type],
            'enrollments_by_type': [{'type': t or '—', 'count': c} for t, c in enr_by_type],
            'registration_types': reg_types,
        },
        'people': {
            'members_total': members_total,
            'members_banned': members_banned,
            'members_enrolled_ever': enrolled_ever,
            'members_enrolled_term': cur.get('students', 0),
            'teachers_total': teachers_total,
            'teachers_active': active_teachers,
            'applicants': db.scalar(select(func.count(TeacherApplicant.id)).where(*app_scope)) or 0,
        },
        'feedback': {
            'total': fb_total,
            'complaints': fb_count(Feedback.kind == 'complaint'),
            'suggestions': fb_count(Feedback.kind == 'suggestion'),
            'answered': fb_answered,
            'pending': fb_total - fb_answered,
            'answer_rate': round(fb_answered * 100 / fb_total) if fb_total else None,
            'monthly': monthly,
        },
    }


# ===========================================================================
# گزارش کلی
# ===========================================================================
def _as_list(v):
    return list(v) if isinstance(v, (list, tuple)) else []


@router.get('/general-report/')
def general_report_options(db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    terms = sorted(db.scalars(select(AcademicTerm)), key=lambda t: (-t.year, t.order, t.id))
    scope = officer_scope(db, p)
    return {
        'terms': [{'id': t.id, 'year': t.year, 'code': term_code(t), 'label': f'دوره {term_code(t)} سال {t.year}'} for t in terms],
        'branches': list(scope) if scope is not None else sorted(db.scalars(select(Branch.name))),
        'departments': sorted(set(db.scalars(select(Department.name)))),
    }


@router.post('/general-report/')
def general_report_run(body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal = Depends(require_manager)):
    term_ids = [int(x) for x in _as_list(body.get('terms')) if str(x).isdigit() and int(x) <= 2147483647]
    branches = [b for b in _as_list(body.get('branches')) if b]
    scope = officer_scope(db, p)
    if scope is not None:
        branches = [b for b in branches if branch_allowed(scope, b)] or list(scope) or ['__none__']
    depts = set(_as_list(body.get('departments')))
    types = set(_as_list(body.get('types')))
    gender = body.get('gender') or 'both'
    gender = {'مردانه': 'مرد', 'زنانه': 'زن'}.get(gender, gender)
    member_gender = dict(db.execute(select(Member.id, Member.gender)).all())
    op = body.get('op') or 'gte'
    try:
        n = int(body.get('count'))
    except (TypeError, ValueError):
        return JSONResponse({'detail': 'تعداد دفعات ثبت‌نام را وارد کنید.'}, status_code=400)
    if op not in ('gt', 'eq', 'lt'):
        return JSONResponse({'detail': 'شرط تعداد نامعتبر است.'}, status_code=400)

    term_pairs = {(t.year, t.order) for t in db.scalars(select(AcademicTerm).where(AcademicTerm.id.in_(term_ids)))} \
        if term_ids else None
    term_id_set = set(term_ids)
    cache = {}

    def branch_ok(name):
        if not branches:
            return True
        if name not in cache:
            cache[name] = any(same_branch(name, b) for b in branches)
        return cache[name]

    count_sel = defaultdict(int)
    count_all = defaultdict(int)

    # ثبت‌نام کلاس‌ها (از نسخه‌ی ثابت؛ اگر کلاس هنوز هست، از کلاس)
    q = select(Enrollment, Class, Department.name, AcademicTerm.year, AcademicTerm.order) \
        .outerjoin(Class, Class.id == Enrollment.class_obj_id) \
        .outerjoin(Department, Department.id == Class.department_id) \
        .outerjoin(AcademicTerm, AcademicTerm.id == Class.term_id).order_by(Enrollment.id)
    for e, c, cdept, cyear, corder in db.execute(q):
        count_all[e.member_id] += 1
        ctype = e.class_type or (c.class_type if c else '')
        branch = e.branch or (c.branch if c else '')
        dept = e.department_name or (cdept if c and c.department_id else '') or ''
        year = e.term_year if e.term_year is not None else (cyear if c and c.term_id else None)
        order = e.term_order if e.term_order is not None else (corder if c and c.term_id else None)
        if term_pairs is not None and (year, order) not in term_pairs:
            continue
        if types and ctype not in types:
            continue
        if not branch_ok(branch):
            continue
        if depts and dept not in depts:
            continue
        if gender != 'both' and member_gender.get(e.member_id) != gender:
            continue
        count_sel[e.member_id] += 1

    # سمینارها: جنسیت ندارند؛ فقط وقتی «هر دو» انتخاب باشد حساب می‌شوند
    q = select(SeminarEnrollment, Seminar, Department.name) \
        .outerjoin(Seminar, Seminar.id == SeminarEnrollment.seminar_id) \
        .outerjoin(Department, Department.id == Seminar.department_id).order_by(SeminarEnrollment.id)
    for se, s, sdept in db.execute(q):
        count_all[se.member_id] += 1
        if s is None:
            continue
        if gender != 'both' and member_gender.get(se.member_id) != gender:
            continue
        if types and 'سمینار' not in types:
            continue
        if term_id_set and s.term_id not in term_id_set:
            continue
        if not branch_ok(s.branch):
            continue
        if depts and sdept not in depts:
            continue
        count_sel[se.member_id] += 1

    def match(v):
        return v > n if op == 'gt' else (v == n if op == 'eq' else v < n)

    ids = [m for m, v in count_sel.items() if v > 0 and match(v)]
    members = {}
    if ids:
        for m, u in db.execute(select(Member, User).join(User, User.id == Member.user_id).where(Member.id.in_(ids))):
            members[m.id] = (m, u)
    rows = []
    for mid in ids:
        pair = members.get(mid)
        if not pair:
            continue
        m, u = pair
        rows.append({
            'national_id': m.national_id, 'name': f'{u.first_name} {u.last_name}'.strip(),
            'branch': m.branch, 'province': m.province, 'count': count_sel[mid], 'total': count_all[mid],
        })
    rows.sort(key=lambda r: (-r['count'], r['name']))
    return {'rows': rows, 'total_people': len(rows)}


@router.put('/general-report/')
@router.patch('/general-report/')
@router.delete('/general-report/')
@router.post('/analytics/')
@router.put('/analytics/')
@router.patch('/analytics/')
@router.delete('/analytics/')
def reports_not_allowed(request: Request, p: Principal = Depends(require_manager)):
    return _not_allowed(request)
