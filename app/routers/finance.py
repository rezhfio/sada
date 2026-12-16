# -*- coding: utf-8 -*-
"""
امور مالی («مدیر کل»: همه‌ی شعب؛ «مسئول آموزش»: فقط شعبه‌ی خودش):
  GET  /api/finance/terms/?branch=            همه‌ی دوره‌ها
  GET  /api/finance/fee-sheet/?branch=&term=  مدرسین و کلاس‌های دوره با ساعت خودکار و دستی
  POST /api/finance/fee-sheet/                ذخیره‌ی نرخ/ساعت‌های دستی/توضیحات/اضافه حق‌التدریس و محاسبه‌ی حق‌التدریس
"""
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from .. import section_access, term_access
from ..auth import Principal
from ..common import Body, forbidden, read_body
from ..db import get_db
from ..finance_calc import build, canonical_branch
from ..models import AcademicTerm, FeeSheet
from ..permissions import branch_allowed, officer_scope, require_staff, same_branch
from ..sections import can, require_perm
from .calendar import term_code
from .classmgmt_classes import _not_allowed

router = APIRouter(prefix='/api/finance')


def _bad(message):
    return JSONResponse({'detail': message}, status_code=400)


def _term_out(term):
    code = term_code(term)
    return {'id': term.id, 'label': f'دوره {code} سال {term.year}', 'code': code, 'year': term.year}


def _check_own_branch(db: Session, p: Principal, branch):
    """مسئول آموزش فقط به امور مالی شعبه‌ی خودش دسترسی دارد."""
    if not branch_allowed(officer_scope(db, p), branch):
        raise forbidden('شما فقط به امور مالی شعبه‌ی خودتان دسترسی دارید.')


def _clean_extras(raw, teachers):
    """اعتبارسنجی «اضافه حق‌التدریس»؛ خروجی: (فهرست پاک‌شده, پیام خطا)."""
    if not isinstance(raw, list):
        return None, 'اضافه حق‌التدریس نامعتبر است.'
    if len(raw) > 100:
        return None, 'تعداد مورد‌های اضافه حق‌التدریس بیش از حد مجاز است.'
    valid = {t['id']: {c['department'] for c in t['classes']} for t in teachers}
    out = []
    for i, e in enumerate(raw, start=1):
        if not isinstance(e, dict):
            return None, 'اضافه حق‌التدریس نامعتبر است.'
        try:
            amount = int(e.get('amount'))
        except (TypeError, ValueError):
            return None, f'مبلغ اضافه حق‌التدریس (مورد {i}) باید عدد باشد.'
        if amount <= 0 or amount > 10**12:
            return None, f'مبلغ اضافه حق‌التدریس (مورد {i}) نامعتبر است.'
        dept = str(e.get('department') or '').strip()
        if not dept:
            return None, f'دپارتمان اضافه حق‌التدریس (مورد {i}) را انتخاب کنید.'
        reason = str(e.get('reason') or '').strip()
        if not reason:
            return None, f'دلیل اضافه حق‌التدریس (مورد {i}) را بنویسید.'
        ids = []
        for x in (e.get('teachers') if isinstance(e.get('teachers'), list) else []):
            if str(x).isdigit() and int(x) in valid and int(x) not in ids:
                if dept not in valid[int(x)]:
                    return None, f'مدرسِ انتخاب‌شده (مورد {i}) در دپارتمان «{dept}» کلاسی ندارد.'
                ids.append(int(x))
        if not ids:
            return None, f'برای اضافه حق‌التدریس (مورد {i}) دست‌کم یک مدرس انتخاب کنید.'
        out.append({'amount': amount, 'department': dept, 'teachers': ids, 'reason': reason[:500]})
    return out, None


def _ctx(db: Session, data):
    """شعبه و دوره‌ی درخواست؛ نامعتبر ← پاسخ ۴۰۰."""
    branch = canonical_branch(db, data.get('branch', '') or '')
    raw = str(data.get('term', ''))
    term = db.get(AcademicTerm, int(raw)) if raw.isdigit() and int(raw) <= 2147483647 else None
    if not branch or term is None:
        return None, None, _bad('شعبه یا دوره نامعتبر است.')
    return branch, term, None


@router.get('/terms/')
def fee_terms(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    branch = canonical_branch(db, request.query_params.get('branch', ''))
    if not branch:
        return _bad('شعبه نامعتبر است.')
    _check_own_branch(db, p, branch)
    # امور مالی به همه‌ی دوره‌ها دسترسی دارد (فیلتر «فعال بودن برای شعبه» برداشته شد)
    terms = term_access.all_terms(db)
    out = []
    for t in sorted(terms, key=lambda t: (t.year, t.order)):
        reg = t.registration if isinstance(t.registration, dict) else {}
        try:   # بازه‌ی ثبت‌نام به‌شکل ماه/روز (مثل پاپ‌آپ انتخاب ترم)
            rs = f"{int(reg['start']['m']):02d}/{int(reg['start']['d']):02d}"
            re_ = f"{int(reg['end']['m']):02d}/{int(reg['end']['d']):02d}"
        except (TypeError, KeyError, ValueError):
            rs = re_ = ''
        out.append({'id': t.id, 'year': t.year, 'code': term_code(t), 'label': f'دوره {term_code(t)} سال {t.year}',
                    'reg_start': rs, 'reg_end': re_})
    return {'branch': branch, 'terms': out}


@router.get('/fee-sheet/')
def fee_sheet_get(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    branch, term, err = _ctx(db, request.query_params)
    if err:
        return err
    _check_own_branch(db, p, branch)
    if not section_access.allowed(db, 'finance', term.id, branch):
        return JSONResponse({'detail': section_access.MESSAGES['finance']}, status_code=403)
    sheet = db.scalars(select(FeeSheet).where(FeeSheet.branch == branch, FeeSheet.term_id == term.id)).first()
    return {'branch': branch, 'term': _term_out(term), 'rate': sheet.rate if sheet else 0,
            'extras': list(sheet.extras or []) if sheet else [],
            'teachers': build(db, branch, term, sheet)}


@router.post('/fee-sheet/')
def fee_sheet_post(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_staff)):
    branch, term, err = _ctx(db, body)
    if err:
        return err
    _check_own_branch(db, p, branch)
    if not section_access.allowed(db, 'finance', term.id, branch):
        return JSONResponse({'detail': section_access.MESSAGES['finance']}, status_code=403)
    sheet = db.scalars(select(FeeSheet).where(FeeSheet.branch == branch, FeeSheet.term_id == term.id)).first()
    try:
        rate = int(body.get('rate') or 0)
    except (TypeError, ValueError):
        return _bad('هزینه‌ی هر ساعت باید عدد باشد.')
    if rate <= 0:
        return _bad('هزینه‌ی حق‌التدریس هر ساعت را (به تومان) وارد کنید.')
    if rate > 9223372036854775807:
        return _bad('هزینه‌ی هر ساعت باید عدد باشد.')
    if sheet is None or sheet.rate != rate:
        require_perm(p, 'finance.calc.rate')
    # ساعت‌های دستی: فقط عدد نامنفی
    overrides = {}
    raw_over = body.get('overrides') or {}
    if not isinstance(raw_over, dict):
        return _bad('ساعت‌های وارد‌شده باید عدد باشند.')
    for k, v in raw_over.items():
        if v in (None, ''):
            continue
        try:
            h = float(v)
            key = str(int(k))
        except (TypeError, ValueError):
            return _bad('ساعت‌های وارد‌شده باید عدد باشند.')
        if h < 0 or h > 1000:
            return _bad('ساعت تدریس باید بین ۰ تا ۱۰۰۰ باشد.')
        overrides[key] = round(h, 2)
    raw_notes = body.get('notes') or {}
    try:
        notes = {str(int(k)): str(v)[:500] for k, v in (raw_notes.items() if isinstance(raw_notes, dict) else [])
                 if str(v).strip()}
    except (TypeError, ValueError):
        return _bad('ساعت‌های وارد‌شده باید عدد باشند.')
    raw_sel = body.get('teachers') or []
    selected = {int(x) for x in (raw_sel if isinstance(raw_sel, list) else []) if str(x).isdigit()}

    # اضافه حق‌التدریس: هر مورد = مبلغ برای هر مدرسِ انتخاب‌شده + دپارتمان + دلیل (اجباری)
    extras = None
    if body.get('extras') is not None:
        extras, err = _clean_extras(body.get('extras'), build(db, branch, term, None))
        if err:
            return _bad(err)
        if extras != list(sheet.extras or []) if sheet else bool(extras):
            require_perm(p, 'finance.calc.extra')

    # بدون دسترسی، ساعت‌های دستی و توضیحاتِ ذخیره‌شده دست‌نخورده می‌مانند
    if not can(p, 'finance.calc.hours'):
        overrides = dict(sheet.overrides or {}) if sheet else {}
    if not can(p, 'finance.calc.notes'):
        notes = dict(sheet.notes or {}) if sheet else {}
    if sheet is None:
        sheet = FeeSheet(branch=branch, term_id=term.id)
        db.add(sheet)
    sheet.rate, sheet.overrides, sheet.notes, sheet.updated_by_id = rate, overrides, notes, p.user.id
    if extras is not None:
        sheet.extras = extras
    db.commit()
    extras = list(sheet.extras or [])

    teachers = [t for t in build(db, branch, term, sheet) if not selected or t['id'] in selected]
    rows, total_h, total_amt, total_extra = [], Decimal('0'), 0, 0
    for t in teachers:
        base = int(round(Decimal(str(t['hours'])) * rate))
        t_extras = [{'amount': e['amount'], 'department': e['department'], 'reason': e['reason']}
                    for e in extras if t['id'] in e['teachers']]
        extra_sum = sum(e['amount'] for e in t_extras)
        total_h += Decimal(str(t['hours']))
        total_amt += base + extra_sum
        total_extra += extra_sum
        rows.append({**t, 'base_amount': base, 'extras': t_extras, 'extra_total': extra_sum, 'amount': base + extra_sum})
    code = term_code(term)
    audit_mod.record(request, 'finance', 'fee_sheet_calc',
                     f'محاسبه‌ی حق‌التدریس شعبه‌ی «{branch}» دوره‌ی {code} سال {term.year} ({len(rows)} مدرس، نرخ {rate:,} تومان)',
                     target_type='حق‌التدریس', target_label=f'{branch} - دوره {code}', branch=branch)
    students = sum(c['students'] for t in rows for c in t['classes'])
    return {
        'branch': branch, 'term': _term_out(term), 'rate': rate, 'rows': rows,
        'total_hours': float(total_h), 'total_amount': total_amt, 'total_extra': total_extra, 'extras': extras,
        'hours_inperson': round(sum(t['hours_inperson'] for t in rows), 2),
        'hours_virtual': round(sum(t['hours_virtual'] for t in rows), 2),
        # سرانه فقط بر اساس حق‌التدریسِ ساعتی (بدون اضافه‌ها) تا با «سرانه‌ی آموزشی» گزارشات یکی بماند
        'students': students, 'per_capita': int(round((total_amt - total_extra) / students)) if students else None,
    }


@router.put('/fee-sheet/')
@router.patch('/fee-sheet/')
@router.delete('/fee-sheet/')
@router.post('/terms/')
@router.put('/terms/')
@router.patch('/terms/')
@router.delete('/terms/')
def finance_not_allowed(request: Request, p: Principal = Depends(require_staff)):
    return _not_allowed(request)
