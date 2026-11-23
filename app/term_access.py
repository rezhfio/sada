# -*- coding: utf-8 -*-
"""
منطق «دسترسی به دوره‌ها» (فعال/غیرفعال‌بودن هر دوره برای هر شعبه) و «وضعیت به‌روزبودن تقویم»
(همان academic_calendar/term_access.py و state.py جنگو).

قاعده:
  * رکورد صریح TermBranchAccess برای (دوره، شعبه) همیشه مقدم است.
  * اگر رکوردی نباشد: دوره‌ی کنونی + یک دوره‌ی قبل + یک دوره‌ی بعد (به ترتیب زمانی در کل تقویم) در همه‌ی شعب فعال‌اند.
  * سالِ تمام‌شده از وسط سال بعد (اول مهر) از «دسترسی به دوره‌ها» حذف می‌شود.
  * برای کلاس ملی/بدون شعبه، دوره‌ای که حتی در یک شعبه فعال باشد پذیرفته می‌شود.
"""
import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .ban_utils import today
from .models import AcademicTerm, Branch, TermBranchAccess
from .permissions import canonical_branch_name
from .utils import gregorian_to_jalali, today_jalali

STALE_MESSAGE = ('تقویم آموزشی به‌روز نیست. لطفاً برای سال جدید تقویم آموزشی را ثبت کنید؛ '
                 'تا آن زمان انجام هیچ کار دیگری ممکن نیست.')

# ماهی که از آن، سالِ قبل از «دسترسی به دوره‌ها» کنار می‌رود (۷ = مهر، وسط سال)
HIDE_PREV_YEAR_FROM_MONTH = 7


def calendar_status(db: Session):
    """{'stale': bool, 'current_year', 'latest_year', 'message'}؛ بدون هیچ دوره‌ای قفل نمی‌شود."""
    current_year = today_jalali()[0]
    latest = db.scalar(select(func.max(AcademicTerm.year)))
    return {
        'stale': latest is not None and latest < current_year,
        'current_year': current_year,
        'latest_year': latest,
        'message': STALE_MESSAGE,
    }


def all_terms(db: Session):
    return list(db.scalars(select(AcademicTerm).order_by(AcademicTerm.year, AcademicTerm.order)))


def current_term(terms):
    """دوره‌ای که امروز در بازه‌ی برگزاری کلاس‌هایش است؛ وگرنه آخرین دوره‌ی شروع‌شده؛ وگرنه آخرین دوره."""
    if not terms:
        return None
    t = today()
    jy, jm, jd = gregorian_to_jalali(t.year, t.month, t.day)
    started = []
    for term in terms:
        try:
            s, e = term.classes['start'], term.classes['end']
            s_key, e_key = (int(s['m']), int(s['d'])), (int(e['m']), int(e['d']))
        except (TypeError, KeyError, ValueError):
            continue
        if term.year == jy and s_key <= (jm, jd) <= e_key:
            return term
        if (term.year, s_key[0], s_key[1]) <= (jy, jm, jd):
            started.append(term)
    return started[-1] if started else terms[-1]


def is_year_hidden(year, on_date=None):
    """
    قبلاً سال‌های تمام‌شده خودکار از «دسترسی به دوره‌ها» کنار می‌رفتند.
    به درخواست مدیر این کنار رفتن خودکار حذف شد: هیچ سالی پنهان نمی‌شود و همه‌ی تقویم‌ها می‌مانند.
    """
    return False


def default_window_ids(terms):
    """شناسه‌ی دوره‌ی کنونی، یکی قبل و یکی بعد از آن (به‌ترتیب زمانی)."""
    cur = current_term(terms)
    if cur is None:
        return set()
    i = terms.index(cur)
    return {t.id for t in terms[max(0, i - 1): i + 2]}


def branch_names(db: Session):
    return sorted(db.scalars(select(Branch.name)))


def access_matrix(db: Session, terms=None, branches=None):
    """{(term_id, branch): bool} برای همه‌ی دوره‌ها و شعب، با اعمال پیش‌فرض."""
    terms = terms if terms is not None else all_terms(db)
    branches = branches if branches is not None else branch_names(db)
    default_ids = default_window_ids(terms)
    explicit = {(r.term_id, r.branch): r.is_active for r in db.scalars(select(TermBranchAccess))}
    hidden = {t.id for t in terms if is_year_hidden(t.year)}
    return {(t.id, b): (t.id not in hidden) and explicit.get((t.id, b), t.id in default_ids)
            for t in terms for b in branches}


def active_branches_of(db: Session, term, terms=None, branches=None):
    """نام شعبی که این دوره برایشان فعال است."""
    branches = branches if branches is not None else branch_names(db)
    m = access_matrix(db, terms or all_terms(db), branches)
    return [b for b in branches if m[(term.id, b)]]


def is_term_active(db: Session, term, branch=''):
    """آیا دوره برای شعبه فعال است؟ branch خالی (ملی) = فعال در هر شعبه‌ای."""
    if term is None:
        return True
    terms = all_terms(db)
    branches = branch_names(db)
    if branch:
        branch = canonical_branch_name(db, branch) or branch
        if branch not in branches:        # شعبه‌ی ناشناخته: فقط پیش‌فرض
            return term.id in default_window_ids(terms)
        return access_matrix(db, terms, [branch])[(term.id, branch)]
    return any(access_matrix(db, terms, branches)[(term.id, b)] for b in branches) if branches \
        else term.id in default_window_ids(terms)


def active_terms_for(db: Session, branch=None):
    """دوره‌های فعال برای یک شعبه (یا در هر شعبه‌ای اگر branch=None)، به‌ترتیب زمانی."""
    terms = all_terms(db)
    branches = branch_names(db)
    if branch:
        branch = canonical_branch_name(db, branch) or branch
        m = access_matrix(db, terms, [branch])
        return [t for t in terms if m[(t.id, branch)]]
    m = access_matrix(db, terms, branches)
    if not branches:
        ids = default_window_ids(terms)
        return [t for t in terms if t.id in ids]
    return [t for t in terms if any(m[(t.id, b)] for b in branches)]
