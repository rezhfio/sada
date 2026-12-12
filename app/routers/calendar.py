# -*- coding: utf-8 -*-
"""
API تقویم آموزشی (همان academic_calendar/views.py جنگو):

  GET    /api/calendar/?year=            تقویم یک سال به شکلی که سایت اصلی نمایش می‌دهد (عمومی)
  GET    /api/calendar/status/           آیا تقویم به‌روز است؟ (عمومی)
  GET    /api/calendar/years/            سال‌های ثبت‌شده (عمومی)
  DELETE /api/calendar/years/<year>/     حذف تقویم یک سالِ آینده (مدیر کل)
  GET/POST /api/calendar/terms/ ، GET/PUT/PATCH/DELETE /api/calendar/terms/<id>/   دوره‌ها (خواندن عمومی، نوشتن مدیر کل)
  GET/POST /api/calendar/pdf/            فایل PDF رسمی تقویم (دانلود عمومی، آپلود مدیر کل)
  GET /api/calendar/term-access/ ، /<id>/ (GET/PUT) ، /available/              دسترسی دوره‌ها به شعب
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import term_access
from ..auth import Principal, current_principal
from ..common import (
    ApiError, Audit, Body, MSG_NULL, MSG_REQUIRED, Validator, detail_error, iso, media_url, not_found, read_body,
    save_upload,
)
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..models import AcademicTerm, Branch, CalendarDocument, Class, Seminar, TermBranchAccess
from ..permissions import (
    FORBIDDEN, NOT_AUTH, ROLE_MANAGER, ROLE_OFFICER, officer_branch_name, require_manager, require_staff, staff_role,
)
from ..utils import to_persian_digits, today_jalali

router = APIRouter(prefix='/api/calendar')


# ---------------------------------------------------------------------------
# دسترسی: خواندن برای همه، نوشتن فقط مدیر کل (ReadOnlyOrEducationManager)
# ---------------------------------------------------------------------------
def read_open_write_manager(request: Request, p: Principal | None = Depends(current_principal)):
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return p
    if p is None:
        raise ApiError({'detail': NOT_AUTH}, 403)
    if staff_role(p) != ROLE_MANAGER:
        raise ApiError({'detail': FORBIDDEN}, 403)
    return p


# ---------------------------------------------------------------------------
# خروجی‌ها
# ---------------------------------------------------------------------------
def term_code(t: AcademicTerm):
    """برچسب نمایشی دوره، مثل «۰۱»."""
    return to_persian_digits(t.order)


def term_str(t: AcademicTerm):
    return f'دوره {term_code(t)} - سال {t.year}'


def term_out(t: AcademicTerm):
    return {'id': t.id, 'year': t.year, 'order': t.order, 'code': term_code(t), 'registration': t.registration,
            'classes': t.classes, 'move': t.move, 'exam': t.exam, 'is_active': t.is_active}


def period_out(t: AcademicTerm):
    """همان ساختار CALENDAR_DATA.periods[i] که سایت اصلی انتظار دارد."""
    return {'period': term_code(t), 'regStart': t.registration['start'], 'regEnd': t.registration['end'],
            'classStart': t.classes['start'], 'classEnd': t.classes['end'],
            'moveStart': t.move['start'], 'moveEnd': t.move['end'],
            'examStart': t.exam['start'], 'examEnd': t.exam['end']}


def _int_param(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        raise detail_error('مقدار سال معتبر نیست.')


# ---------------------------------------------------------------------------
# تقویم عمومی، وضعیت و سال‌ها
# ---------------------------------------------------------------------------
@router.get('/')
def public_calendar(year: str = '', db: Session = Depends(get_db)):
    if year:
        y = _int_param(year)
    else:
        # سالِ پیش‌فرض: فقط تقویمِ «سال جاری شمسی»؛ اگر ثبت نشده باشد، سایت «به‌زودی» نشان می‌دهد
        y = today_jalali()[0]
        exists = db.scalars(select(AcademicTerm.id).where(AcademicTerm.is_active.is_(True), AcademicTerm.year == y)).first()
        if exists is None:
            return {'year': None, 'periods': []}
    terms = db.scalars(select(AcademicTerm).where(AcademicTerm.year == y, AcademicTerm.is_active.is_(True))
                       .order_by(AcademicTerm.order))
    return {'year': y, 'periods': [period_out(t) for t in terms]}


@router.get('/status/')
def calendar_status(db: Session = Depends(get_db)):
    return term_access.calendar_status(db)


@router.get('/years/')
def calendar_years(db: Session = Depends(get_db)):
    years = sorted(set(db.scalars(select(AcademicTerm.year))), reverse=True)
    return {'years': years, 'current_year': today_jalali()[0]}


def _year_delete_block_reason(db: Session, year, terms=None):
    """چرا حذف این سال ممکن نیست؟ (None = مجاز)"""
    if year <= today_jalali()[0]:
        return 'سال جاری و سال‌های گذشته قابل حذف نیستند؛ فقط سال‌های آینده را می‌توان حذف کرد.'
    if terms is None:
        terms = list(db.scalars(select(AcademicTerm).where(AcademicTerm.year == year)))
    for t in terms:
        if db.scalars(select(Class.id).where(Class.term_id == t.id)).first() is not None \
                or db.scalars(select(Seminar.id).where(Seminar.term_id == t.id)).first() is not None:
            return 'برای این سال کلاس یا سمینار ثبت شده است؛ ابتدا باید آن‌ها حذف شوند.'
    return None


@router.delete('/years/{year}/')
def year_delete(year: str, request: Request, db: Session = Depends(get_db),
                p: Principal | None = Depends(read_open_write_manager)):
    try:
        y = int(year)
    except ValueError:
        raise not_found()
    terms = list(db.scalars(select(AcademicTerm).where(AcademicTerm.year == y)))
    if not terms:
        return JSONResponse({'detail': 'تقویمی برای این سال ثبت نشده است.'}, status_code=404)
    reason = _year_delete_block_reason(db, y, terms)
    if reason:
        return JSONResponse({'detail': reason}, status_code=400)
    db.execute(delete(AcademicTerm).where(AcademicTerm.year == y))
    db.execute(delete(CalendarDocument).where(CalendarDocument.year == y))
    db.commit()
    audit_mod.record(request, 'settings', 'calendar_year_delete', f'حذف تقویم آموزشی سال {y} ({len(terms)} دوره)',
                     target_type='تقویم آموزشی', target_label=f'سال {y}')
    return {'deleted': len(terms)}


# ---------------------------------------------------------------------------
# دوره‌ها (CRUD)
# ---------------------------------------------------------------------------
_RANGE_MSG = 'این فیلد باید شامل start و end باشد، مثلاً {"start":{"m":1,"d":7},"end":{"m":1,"d":13}}'


def _range_error(value):
    """اعتبارسنجی بازه‌ی تاریخ (validate_date_range)؛ پیام خطا یا None."""
    if not isinstance(value, dict) or 'start' not in value or 'end' not in value:
        return _RANGE_MSG
    for key in ('start', 'end'):
        point = value[key]
        if not isinstance(point, dict) or 'm' not in point or 'd' not in point:
            return f'"{key}" باید شامل m (ماه) و d (روز) باشد'
        try:
            month, day = int(point['m']), int(point['d'])
        except (TypeError, ValueError):
            return 'ماه و روز باید عدد باشند'
        if not (1 <= month <= 12):
            return 'ماه باید بین ۱ تا ۱۲ باشد'
        if not (1 <= day <= 31):
            return 'روز باید بین ۱ تا ۳۱ باشد'
    return None


def _parse_int(v: Validator, name, minimum, maximum, required=True):
    """IntegerField مثل DRF (عدد یا رشته‌ی عددی)."""
    raw = v._raw(name)
    if raw is not v._raw('\0missing\0'):     # فرستاده شده
        if raw is None:
            v._error(name, MSG_NULL)
            return
        if isinstance(raw, bool) or not isinstance(raw, (int, str)) or (isinstance(raw, str) and not raw.strip().lstrip('-').isdigit()):
            v._error(name, 'یک مقدار عددی معتبر لازم است.')
            return
        value = int(raw)
        if value < minimum:
            v._error(name, f'این مقدار باید بزرگتر یا مساوی با {minimum} باشد.')
            return
        if value > maximum:
            v._error(name, f'این مقدار باید کوچکتر یا مساوی با {maximum} باشد.')
            return
        v.out[name] = value
    elif required and not v.partial:
        v._error(name, MSG_REQUIRED)


def _parse_range(v: Validator, name):
    raw = v._raw(name)
    if raw is v._raw('\0missing\0'):
        if not v.partial:
            v._error(name, MSG_REQUIRED)
        return
    if raw is None:
        v._error(name, MSG_NULL)
        return
    message = _range_error(raw)
    if message:
        v._error(name, message)
        return
    v.out[name] = raw


_BOOL_TRUE = {'true', 'True', 'TRUE', 't', 'T', 'y', 'Y', 'yes', 'YES', 'on', 'ON', '1', 1, True}
_BOOL_FALSE = {'false', 'False', 'FALSE', 'f', 'F', 'n', 'N', 'no', 'NO', 'off', 'OFF', '0', 0, 0.0, False}


def _validate_term(db, body: Body, instance=None, partial=False):
    v = Validator(body, partial)
    _parse_int(v, 'year', 0, 2147483647)
    _parse_int(v, 'order', 0, 32767)
    for name in ('registration', 'classes', 'move', 'exam'):
        _parse_range(v, name)
    if 'is_active' in body.data:
        raw = body.data['is_active']
        if raw is None:
            v._error('is_active', MSG_NULL)
        elif isinstance(raw, (str, int, float)) and raw in _BOOL_TRUE:
            v.out['is_active'] = True
        elif isinstance(raw, (str, int, float)) and raw in _BOOL_FALSE:
            v.out['is_active'] = False
        else:
            v._error('is_active', 'باید یک مقدار منطقی(بولی) معتبر باشد.')
    out = v.finish()
    # یکتایی (سال، شماره‌ی دوره)
    year = out.get('year', instance.year if instance else None)
    order = out.get('order', instance.order if instance else None)
    if year is not None and order is not None and ('year' in out or 'order' in out):
        q = select(AcademicTerm.id).where(AcademicTerm.year == year, AcademicTerm.order == order)
        if instance is not None:
            q = q.where(AcademicTerm.id != instance.id)
        if db.scalars(q).first() is not None:
            raise ApiError({'non_field_errors': ['فیلدهای year, order باید یک مجموعه یکتا باشند.']}, 400)
    return out


def _term_audit(request):
    return Audit(request, 'settings', 'دوره‌ی تقویم آموزشی', label_func=term_str, branch_func=lambda o: '')


def _term_or_404(db, pk):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    term = db.get(AcademicTerm, key)
    if term is None:
        raise not_found('AcademicTerm')
    return term


@router.get('/terms/')
def terms_list(year: str = '', db: Session = Depends(get_db)):
    q = select(AcademicTerm).order_by(AcademicTerm.year, AcademicTerm.order)
    if year:
        try:
            q = q.where(AcademicTerm.year == int(year))
        except ValueError:
            raise detail_error('مقدار سال معتبر نیست.')
    return [term_out(t) for t in db.scalars(q)]


@router.post('/terms/')
def terms_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal | None = Depends(read_open_write_manager)):
    data = _validate_term(db, body)
    term = AcademicTerm(**data)
    if 'is_active' not in data:
        term.is_active = True
    db.add(term)
    db.commit()
    _term_audit(request).create(term, 'term_create', 'افزودن دوره‌ی تقویم آموزشی')
    return JSONResponse(term_out(term), status_code=201)


@router.get('/terms/{pk}/')
def terms_get(pk: str, db: Session = Depends(get_db)):
    return term_out(_term_or_404(db, pk))


def _terms_update(request, pk, body, db, partial):
    term = _term_or_404(db, pk)
    audit = _term_audit(request)
    audit.before(term)
    data = _validate_term(db, body, instance=term, partial=partial)
    for key, value in data.items():
        setattr(term, key, value)
    db.commit()
    audit.update(db, term, 'term_update', 'ویرایش دوره‌ی تقویم آموزشی')
    return term_out(term)


@router.put('/terms/{pk}/')
def terms_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
              p: Principal | None = Depends(read_open_write_manager)):
    return _terms_update(request, pk, body, db, False)


@router.patch('/terms/{pk}/')
def terms_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal | None = Depends(read_open_write_manager)):
    return _terms_update(request, pk, body, db, True)


@router.delete('/terms/{pk}/')
def terms_delete(pk: str, request: Request, db: Session = Depends(get_db),
                 p: Principal | None = Depends(read_open_write_manager)):
    term = _term_or_404(db, pk)
    audit = _term_audit(request)
    audit.before(term)
    reason = _year_delete_block_reason(db, term.year, [term])
    if reason:
        raise ApiError({'detail': [reason]}, 400)
    db.delete(term)
    db.commit()
    audit.delete('term_delete', 'حذف دوره‌ی تقویم آموزشی')
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# فایل PDF تقویم
# ---------------------------------------------------------------------------
def _document_out(request, d: CalendarDocument):
    return {'id': d.id, 'year': d.year, 'pdf': media_url(request, d.pdf), 'uploaded_at': iso(d.uploaded_at)}


@router.get('/pdf/')
def pdf_get(request: Request, year: str = '', db: Session = Depends(get_db)):
    if not year:
        return JSONResponse({'detail': 'پارامتر year لازم است.'}, status_code=400)
    try:
        y = int(year)
    except ValueError:
        return JSONResponse({'detail': 'برای این سال فایل PDF آپلود نشده است.'}, status_code=404)
    doc = db.scalars(select(CalendarDocument).where(CalendarDocument.year == y)).first()
    if doc is None:
        return JSONResponse({'detail': 'برای این سال فایل PDF آپلود نشده است.'}, status_code=404)
    return _document_out(request, doc)


@router.post('/pdf/')
def pdf_post(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
             p: Principal | None = Depends(read_open_write_manager)):
    year = body.get('year')
    pdf = body.files.get('pdf')
    if not year:
        return JSONResponse({'detail': 'سال را مشخص کنید.'}, status_code=400)
    if not pdf:
        return JSONResponse({'detail': 'فایل PDF را انتخاب کنید.'}, status_code=400)
    if not pdf.name.lower().endswith('.pdf'):
        return JSONResponse({'detail': 'فقط فایل با فرمت PDF مجاز است.'}, status_code=400)
    try:
        y = int(year)
    except (TypeError, ValueError):
        return JSONResponse({'detail': 'سال را مشخص کنید.'}, status_code=400)
    stored = save_upload(pdf, 'calendar_pdfs/')
    doc = db.scalars(select(CalendarDocument).where(CalendarDocument.year == y)).first()
    created = doc is None
    if created:
        doc = CalendarDocument(year=y, pdf=stored)
        db.add(doc)
    else:
        doc.pdf = stored
    db.commit()
    audit_mod.record(request, 'settings', 'calendar_pdf_upload',
                     f'{"آپلود" if created else "جایگزینی"} فایل PDF تقویم آموزشی سال {year}',
                     target_type='تقویم آموزشی', target_label=f'سال {year}',
                     changes=[{'field': 'نام فایل', 'old': '', 'new': pdf.name}])
    return JSONResponse(_document_out(request, doc), status_code=201)


# ---------------------------------------------------------------------------
# «دسترسی به دوره‌ها»
# ---------------------------------------------------------------------------
def _fmt_range(r):
    try:
        return (f"{int(r['start']['m']):02d}/{int(r['start']['d']):02d}",
                f"{int(r['end']['m']):02d}/{int(r['end']['d']):02d}")
    except (TypeError, KeyError, ValueError):
        return '', ''


def _term_row(t: AcademicTerm):
    rs, re_ = _fmt_range(t.registration)
    return {'id': t.id, 'year': t.year, 'order': t.order, 'code': f'{t.order:02d}', 'reg_start': rs, 'reg_end': re_}


@router.get('/term-access/available/')
def term_access_available(year: str = '', branch: str = '', db: Session = Depends(get_db),
                          p: Principal = Depends(require_staff)):
    """دوره‌های فعال برای پاپ‌آپ‌های انتخاب دوره؛ مسئول آموزش فقط شعبه‌ی خودش را می‌بیند."""
    chosen = officer_choose_branch(db, p, branch) if staff_role(p) == ROLE_OFFICER else None
    if chosen is None:
        chosen = branch.strip() or None
    active = term_access.active_terms_for(db, chosen)
    out = {'years': sorted({t.year for t in active})}
    if year:
        y = _int_param(year)
        out['year'] = y
        out['terms'] = [_term_row(t) for t in active if str(t.year) == str(y)]
    else:
        out['terms'] = [_term_row(t) for t in active]
    return out


@router.get('/term-access/')
def term_access_get(year: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    terms = term_access.all_terms(db)
    branches = term_access.branch_names(db)
    m = term_access.access_matrix(db, terms, branches)
    if not year:
        years = {}
        for t in (x for x in terms if not term_access.is_year_hidden(x.year)):
            y = years.setdefault(t.year, {'year': t.year, 'terms': 0, 'active_terms': 0})
            y['terms'] += 1
            if any(m[(t.id, b)] for b in branches):
                y['active_terms'] += 1
        return {'years': sorted(years.values(), key=lambda x: x['year'])}
    rows = []
    for t in (x for x in terms if str(x.year) == str(year) and not term_access.is_year_hidden(x.year)):
        n = sum(1 for b in branches if m[(t.id, b)])
        rows.append({**_term_row(t), 'active_count': n, 'total': len(branches),
                     'status': 'all' if branches and n == len(branches) else ('none' if n == 0 else 'partial')})
    return {'year': _int_param(year), 'terms': rows}


@router.get('/term-access/{pk}/')
def term_access_detail(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    term = _plain_term(db, pk)
    if term is None:
        return JSONResponse({'detail': 'دوره پیدا نشد.'}, status_code=404)
    m = term_access.access_matrix(db, term_access.all_terms(db), term_access.branch_names(db))
    rows = sorted(db.scalars(select(Branch)), key=lambda b: (b.province, b.name))
    return {'term': _term_row(term),
            'branches': [{'name': b.name, 'province': b.province, 'active': m[(term.id, b.name)]} for b in rows]}


def _plain_term(db, pk):
    try:
        return db.get(AcademicTerm, int(pk))
    except (TypeError, ValueError):
        return None


@router.put('/term-access/{pk}/')
def term_access_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal = Depends(require_manager)):
    term = _plain_term(db, pk)
    if term is None:
        return JSONResponse({'detail': 'دوره پیدا نشد.'}, status_code=404)
    if term_access.is_year_hidden(term.year):
        return JSONResponse({'detail': 'این سال تمام شده و دیگر در دسترسی به دوره‌ها قابل تغییر نیست.'},
                            status_code=400)
    names = term_access.branch_names(db)
    active = body.get('active')
    if not isinstance(active, list):
        return JSONResponse({'detail': 'فهرست شعب فعال (active) ارسال نشده است.'}, status_code=400)
    try:
        active = set(active)
    except TypeError:
        return JSONResponse({'detail': 'فهرست شعب فعال (active) ارسال نشده است.'}, status_code=400)
    unknown = active - set(names)
    if unknown:
        return JSONResponse({'detail': 'شعبه‌ی نامعتبر: ' + '، '.join(sorted(unknown))}, status_code=400)
    existing = {r.branch: r for r in db.scalars(select(TermBranchAccess).where(TermBranchAccess.term_id == term.id))}
    for b in names:
        row = existing.get(b)
        if row is None:
            db.add(TermBranchAccess(term_id=term.id, branch=b, is_active=b in active))
        else:
            row.is_active = b in active
    db.commit()
    audit_mod.record(request, 'settings', 'term_access_update',
                     f'دسترسی «دوره {term.order:02d} سال {term.year}»: فعال در {len(active)} از {len(names)} شعبه',
                     target_type='دوره', target_label=term_str(term), branch='')
    return {'ok': True, 'active_count': len(active), 'total': len(names)}


# ---------------------------------------------------------------------------
# «دسترسی به بخش‌ها» (تنظیمات دوره): برای هر (شعبه، دوره) بخش‌ها را فعال/غیرفعال می‌کند
# ---------------------------------------------------------------------------
def _sa_ctx(db, data):
    """شعبه و دوره‌ی درخواست؛ نامعتبر ← (None, None, پاسخ ۴۰۰)."""
    from ..permissions import canonical_branch_name
    branch = canonical_branch_name(db, str(data.get('branch', '') or ''))
    raw = str(data.get('term', ''))
    term = db.get(AcademicTerm, int(raw)) if raw.isdigit() and int(raw) <= 2147483647 else None
    if not branch or term is None:
        return None, None, JSONResponse({'detail': 'شعبه یا دوره نامعتبر است.'}, status_code=400)
    return branch, term, None


def _sa_out(db, branch, term):
    from .. import section_access as sa_mod
    f = sa_mod.flags(db, term.id, branch)
    return {'branch': branch, 'term': _term_row(term),
            'sections': [{'key': k, 'label': label, 'active': f[k]} for k, label, _ in sa_mod.SECTIONS]}


@router.get('/section-access/')
def section_access_get(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    branch, term, err = _sa_ctx(db, request.query_params)
    if err:
        return err
    return _sa_out(db, branch, term)


@router.put('/section-access/')
def section_access_put(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal = Depends(require_manager)):
    from .. import section_access as sa_mod
    from ..models import SectionAccess
    branch, term, err = _sa_ctx(db, body)
    if err:
        return err
    given = body.get('sections')
    if not isinstance(given, dict):
        return JSONResponse({'detail': 'فهرست بخش‌ها (sections) ارسال نشده است.'}, status_code=400)
    row = None
    for r in db.scalars(select(SectionAccess).where(SectionAccess.term_id == term.id)):
        if r.branch == branch:
            row = r
            break
    if row is None:
        row = SectionAccess(term_id=term.id, branch=branch)
        db.add(row)
    for k in sa_mod.KEYS:
        if k in given:
            setattr(row, k, bool(given[k]))
    db.commit()
    off = [label for k, label, d in sa_mod.SECTIONS if d and not getattr(row, k)]
    audit_mod.record(request, 'settings', 'section_access_update',
                     f'دسترسی به بخش‌ها «{branch}» - {term_str(term)}'
                     + (': غیرفعال: ' + '، '.join(off) if off else ''),
                     target_type='دوره', target_label=term_str(term), branch=branch)
    return _sa_out(db, branch, term)
