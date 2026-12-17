# -*- coding: utf-8 -*-
"""
API نیروی انسانی، شعب و متقاضیان تدریس (همان مسیرها و خروجی‌های core/views.py در جنگو).

  /api/core/branches/                 شعب (خواندن برای همه، نوشتن فقط مدیر کل)
  /api/core/employees/                مدرسین (فقط کارکنان؛ مسئول فقط شعبه‌ی خودش)
  /api/core/staff/                    مدیر کل/مسئول آموزش (فقط مدیر کل) + /<id>/access/
  /api/core/teacher-applicants/       درخواست همکاری مدرس (ثبت عمومی) + /<id>/approve/
  /api/core/my-profile/               اطلاعات حساب خودِ مدیر/مسئول
"""
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from ..auth import Principal, current_principal
from ..branch_refs import branch_impact, delete_branch_data, employees_of_branch, rename_branch_references
from ..common import (
    ApiError, Audit, Body, FieldError, Validator, detail_error, forbidden, iso, media_url, not_found,
    password_change_changes, read_body, save_upload, throttle_hit, throttled_error,
)
from ..core_validators import (
    EDUCATION_LEVELS, IRAN_PROVINCES, TEACHING_TYPES, check_photo_file, check_resume_file, clean_birth_date,
    clean_education, clean_iban, clean_mobile, clean_national_id, clean_string_list,
)
from ..db import get_db
from ..permissions import branch_allowed, officer_choose_branch, officer_scope
from ..iban import bank_of
from ..models import Branch, Employee, TeacherApplicant, User
from ..permissions import (
    ROLE_MANAGER, ROLE_OFFICER, ROLE_TEACHER, STAFF_ROLES, canonical_branch_name, officer_branch_name,
    require_manager, require_staff, same_branch, staff_role,
)
from ..sections import ALL_KEYS, GRANT_KEYS, LABELS, PATHS, TREE, can, pack, require_perm, stored_denied, stored_grants
from ..security import VAULT_EXCLUDED_ROLES, set_user_password, vault_decrypt
from ..services import ApprovalError, approve_teacher_applicant, create_user, ensure_username_available
from ..utils import gregorian_to_jalali

router = APIRouter(prefix='/api/core')


# ---------------------------------------------------------------------------
# کمک‌ها
# ---------------------------------------------------------------------------
def _get_or_404(db: Session, model, pk):
    try:
        key = int(pk)
    except (TypeError, ValueError):
        raise not_found()
    obj = db.get(model, key)
    if obj is None:
        raise not_found(model.__name__)
    return obj


def _no_content():
    return Response(status_code=204)


def _canonical_branch(db, value):
    """شعبه باید یکی از شعبِ جدول Branch باشد؛ نام استاندارد برگردانده می‌شود."""
    canonical = canonical_branch_name(db, value)
    if canonical is None:
        raise FieldError('شعبه‌ی انتخاب‌شده در لیست شعب وجود ندارد.')
    return canonical


def _fk_audit(db_session=None):
    return None


def _scope_officer(db, p, rows):
    """مسئول آموزش فقط رکوردهای شعبه‌ی خودش را می‌بیند (مدیر: همه)."""
    scope = officer_scope(db, p)
    if scope is None:
        return rows
    return [r for r in rows if branch_allowed(scope, r.branch)]


def _ensure_username_format(username):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
        raise detail_error('نام کاربری فقط می‌تواند شامل حروف/رقم انگلیسی و . _ - باشد.')
    if not 3 <= len(username) <= 30:
        raise detail_error('نام کاربری باید بین ۳ تا ۳۰ کاراکتر باشد.')


def _ensure_username(db, username, exclude_user_pk=None):
    try:
        ensure_username_available(db, username, exclude_user_pk=exclude_user_pk)
    except ApprovalError as e:
        raise detail_error(str(e))


def _ensure_password_strength(password):
    if len(password) < 6:
        raise detail_error('رمز عبور باید حداقل ۶ کاراکتر باشد.')
    if len(password) > 64:
        raise detail_error('رمز عبور نباید بیشتر از ۶۴ کاراکتر باشد.')


# ---------------------------------------------------------------------------
# شعب
# ---------------------------------------------------------------------------
def branch_out(b: Branch):
    return {'id': b.id, 'name': b.name, 'province': b.province, 'address': b.address, 'phone': b.phone,
            'is_active': b.is_active}


def _validate_branch(db, body: Body, instance=None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=150)
    if 'name' in v.out:
        # یکتایی نام (با خودِ شعبه در ویرایش مقایسه نمی‌شود)
        q = select(Branch).where(Branch.name == v.out['name'])
        if instance is not None:
            q = q.where(Branch.id != instance.id)
        if db.scalars(q).first() is not None:
            v._error('name', 'شعبه با این نام شعبه از قبل موجود است.')
    v.char('province', required=False, allow_blank=True, max_length=100)
    if 'province' in v.out:
        value = (v.out['province'] or '').strip()
        if value not in IRAN_PROVINCES:
            v._error('province', 'استان شعبه را از لیست انتخاب کنید.')
            v.out.pop('province', None)
        else:
            v.out['province'] = value
    v.char('address', required=False, allow_blank=True, max_length=300)
    v.char('phone', required=False, allow_blank=True, max_length=30)
    if 'is_active' in body:
        if not isinstance(body.get('is_active'), bool):
            raise ApiError({'is_active': ['مقدار فعال/غیرفعال نامعتبر است.']}, 400)
    out = v.finish()
    if 'is_active' in body:
        out['is_active'] = body.get('is_active')
    if instance is None and not out.get('province'):
        raise ApiError({'province': ['استان شعبه را انتخاب کنید.']}, 400)
    return out


@router.get('/branches/')
def branches_list(db: Session = Depends(get_db)):
    rows = sorted(db.scalars(select(Branch)), key=lambda b: b.name)
    return [branch_out(b) for b in rows]


@router.get('/branches/provinces/')
def branches_provinces():
    return IRAN_PROVINCES


@router.get('/branches/{pk}/impact/')
def branches_impact(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    branch = _get_or_404(db, Branch, pk)
    return branch_impact(db, branch.name)


@router.get('/branches/{pk}/')
def branches_get(pk: str, db: Session = Depends(get_db)):
    return branch_out(_get_or_404(db, Branch, pk))


@router.post('/branches/')
def branches_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal = Depends(require_manager)):
    data = _validate_branch(db, body)
    branch = Branch(name=data['name'], province=data['province'], address=data.get('address', ''),
                    phone=data.get('phone', ''))
    db.add(branch)
    db.commit()
    Audit(request, 'settings', 'شعبه', label_field='name', branch_field='name').create(
        branch, 'branch_create', 'افزودن شعبه')
    return JSONResponse(branch_out(branch), status_code=201)


def _branch_update(request, pk, body, db, partial):
    branch = _get_or_404(db, Branch, pk)
    audit = Audit(request, 'settings', 'شعبه', label_field='name', branch_field='name')
    audit.before(branch)
    data = _validate_branch(db, body, instance=branch, partial=partial)
    old_name = branch.name
    for key, value in data.items():
        setattr(branch, key, value)
    if branch.name != old_name:
        # نام شعبه در جدول‌های دیگر «متن» است؛ با تغییر نام، همه‌ی ارجاع‌ها هم‌زمان به‌روز می‌شوند
        rename_branch_references(db, old_name, branch.name)
    db.commit()
    audit.update(db, branch, 'branch_update', 'ویرایش شعبه')
    return branch_out(branch)


@router.put('/branches/{pk}/')
def branches_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal = Depends(require_manager)):
    return _branch_update(request, pk, body, db, False)


@router.patch('/branches/{pk}/')
def branches_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_manager)):
    return _branch_update(request, pk, body, db, True)


@router.delete('/branches/{pk}/')
def branches_delete(pk: str, request: Request, db: Session = Depends(get_db),
                    p: Principal = Depends(require_manager)):
    raise detail_error('شعبه حذف نمی‌شود؛ به‌جای آن شعبه را غیرفعال کنید.')


# ---------------------------------------------------------------------------
# نیروی انسانی (مدرسین)
# ---------------------------------------------------------------------------
def employee_out(request, e: Employee, db: Session):
    user = db.get(User, e.user_id) if e.user_id else None
    return {
        'id': e.id, 'name': e.name, 'role': e.role, 'depts': e.depts or [], 'reqtype': e.reqtype or [],
        'branch': e.branch, 'phone': e.phone, 'username': user.username if user else None,
        'national_id': e.national_id, 'father_name': e.father_name, 'birth_date': e.birth_date,
        'education_level': e.education_level, 'address': e.address,
        'photo': media_url(request, e.photo), 'resume': media_url(request, e.resume),
        'iban': e.iban, 'iban_bank': bank_of(e.iban),
    }


_BASIC_TEACHER_FIELDS = ('id', 'name', 'role', 'depts', 'reqtype', 'branch')


def _teacher_view(request, p, e: Employee, db: Session):
    """خروجی مدرس متناسب با دسترسی‌های مسئول آموزش."""
    data = employee_out(request, e, db)
    if not can(p, 'hr.teachers'):
        return {k: data[k] for k in _BASIC_TEACHER_FIELDS}
    if not (can(p, 'hr.teachers.info') or can(p, 'hr.teachers.edit')):
        return {k: data[k] for k in _BASIC_TEACHER_FIELDS + ('phone',)}
    return data


def _teacher_audit(request):
    return Audit(request, 'teacher', 'مدرس', label_field='name', branch_field='branch')


def _teachers_for(db, p, role_filter=None):
    q = select(Employee).where(Employee.role == ROLE_TEACHER).order_by(Employee.id)
    if role_filter:
        q = q.where(Employee.role == role_filter)
    return _scope_officer(db, p, list(db.scalars(q)))


def _teacher_or_404(db, p, pk):
    emp = _get_or_404(db, Employee, pk)
    if emp.role != ROLE_TEACHER:
        raise not_found('Employee')
    if not any(r.id == emp.id for r in _scope_officer(db, p, [emp])):
        raise not_found('Employee')
    return emp


@router.get('/employees/')
def employees_list(request: Request, role: str = '', db: Session = Depends(get_db),
                   p: Principal = Depends(require_staff)):
    return [_teacher_view(request, p, e, db) for e in _teachers_for(db, p, role or None)]


@router.get('/employees/{pk}/password/')
def employee_password_view(pk: str, request: Request, db: Session = Depends(get_db),
                           p: Principal = Depends(require_manager)):
    """نمایش رمز فعلی مسئول آموزش/مدرس؛ فقط برای «مدیر کل» (نه مسئول آموزشی که دسترسی گرفته). هر مشاهده در لاگ ثبت می‌شود."""
    if staff_role(p) != ROLE_MANAGER:
        raise detail_error('فقط مدیر کل می‌تواند رمز را ببیند.')
    emp = _get_or_404(db, Employee, pk)
    if emp.role in VAULT_EXCLUDED_ROLES:
        raise detail_error('رمز مدیر کل قابل نمایش نیست.')
    user = db.get(User, emp.user_id) if emp.user_id else None
    if user is None:
        return {'name': emp.name, 'username': None, 'password': None, 'reason': 'no_account'}
    password = vault_decrypt(user.password_vault)
    audit_mod.record(request, 'staff', 'password_view', f'مشاهده‌ی رمز عبور {emp.name}',
                     target_type=emp.role, target_label=emp.name, branch=emp.branch)
    return {'name': emp.name, 'username': user.username, 'password': password, 'reason': None if password else 'not_recorded'}


@router.get('/employees/{pk}/')
def employees_get(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return _teacher_view(request, p, _teacher_or_404(db, p, pk), db)


def _employee_update(request, pk, body, db, p, partial):
    emp = _teacher_or_404(db, p, pk)
    audit = _teacher_audit(request)
    audit.before(emp)

    v = Validator(body, partial)
    v.char('name', max_length=150)
    v.string_list('depts', required=False, check=lambda x: clean_string_list(x, 'دپارتمان‌ها'))
    v.string_list('reqtype', required=False, check=lambda x: clean_string_list(x, 'نوع تدریس', allowed=TEACHING_TYPES))
    v.char('branch', required=False, allow_blank=True, max_length=100, check=lambda x: _canonical_branch(db, x))
    v.char('phone', max_length=20, check=clean_mobile)
    v.char('national_id', required=False, allow_blank=True, max_length=10,
           check=lambda x: clean_national_id(x, allow_blank=True))
    v.char('father_name', required=False, allow_blank=True, max_length=100)
    v.char('birth_date', required=False, allow_blank=True, max_length=20, check=clean_birth_date)
    v.char('education_level', required=False, allow_blank=True, max_length=20, check=clean_education)
    v.char('address', required=False, allow_blank=True, max_length=300)
    v.file('photo', check=check_photo_file)
    v.file('resume', check=check_resume_file)
    v.char('iban', required=False, allow_blank=True, max_length=26, check=clean_iban)
    data = v.finish()

    # مسئول آموزش نمی‌تواند مدرس را به شعبه‌ی دیگری منتقل کند
    if staff_role(p) == ROLE_OFFICER:
        data.pop('branch', None)

    # نام‌کاربری و رمز «حساب ورود» از بدنه‌ی درخواست خوانده می‌شود (فیلد خودِ Employee نیستند)
    username = str(body.get('username') or '').strip()
    password = body.get('password') or ''
    user = db.get(User, emp.user_id) if emp.user_id else None

    username_changed = bool(username) and (user is None or username != user.username)
    if password or username_changed:
        require_perm(p, 'hr.teachers.edit.login')
    if 'iban' in data and data['iban'] != emp.iban:
        require_perm(p, 'hr.teachers.edit.iban')
    if password:
        _ensure_password_strength(password)
    if username_changed:
        _ensure_username_format(username)
        _ensure_username(db, username, exclude_user_pk=user.id if user else None)
    if user is None and username and not password:
        raise detail_error('این مدرس هنوز حساب ورود ندارد؛ برای ساخت آن، رمز عبور را هم وارد کنید.')

    if user is not None:
        if username_changed:
            user.username = username
        if password:
            set_user_password(user, password, vault=True)
    elif username and password:
        user = create_user(db, username, password, vault=True)
        emp.user_id = user.id

    for key, value in data.items():
        if key in ('photo', 'resume'):
            if value is None:
                setattr(emp, key, None)
            else:
                setattr(emp, key, save_upload(value, 'employee_photos/' if key == 'photo' else 'employee_resumes/'))
        else:
            setattr(emp, key, value)
    db.commit()
    extra = password_change_changes(False) if body.get('password') else []
    audit.update(db, emp, 'teacher_update', 'ویرایش اطلاعات مدرس', extra_changes=extra)
    return _teacher_view(request, p, emp, db)


@router.put('/employees/{pk}/')
def employees_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                  p: Principal = Depends(require_staff)):
    return _employee_update(request, pk, body, db, p, False)


@router.patch('/employees/{pk}/')
def employees_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                    p: Principal = Depends(require_staff)):
    return _employee_update(request, pk, body, db, p, True)


@router.delete('/employees/{pk}/')
def employees_delete(pk: str, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require_staff)):
    emp = _teacher_or_404(db, p, pk)
    audit = _teacher_audit(request)
    audit.before(emp)
    user = db.get(User, emp.user_id) if emp.user_id else None
    db.delete(emp)
    db.flush()
    # حذف مدرس، حساب ورودش را هم حذف می‌کند تا نام‌کاربری برای همیشه قفل نماند
    if user is not None:
        db.delete(user)
    db.commit()
    audit.delete('teacher_delete', 'حذف مدرس')
    return _no_content()


# ---------------------------------------------------------------------------
# متصدیان (مدیر کل / مسئول آموزش)
# ---------------------------------------------------------------------------
def _is_self(p: Principal, e: Employee):
    return e.user_id is not None and e.user_id == p.id


def _is_other_manager(p: Principal, e: Employee):
    """مدیر کلِ دیگری که حساب ورود دارد؛ مدیران یکدیگر را ویرایش یا حذف نمی‌کنند."""
    return e.role == ROLE_MANAGER and e.user_id is not None and e.user_id != p.id


def staff_out(p: Principal, e: Employee, db=None):
    user = db.get(User, e.user_id) if db is not None and e.user_id else None
    can_manage = _is_self(p, e) or not _is_other_manager(p, e)
    can_delete = not _is_self(p, e) and not _is_other_manager(p, e)
    return {'id': e.id, 'name': e.name, 'role': e.role, 'branch': e.branch, 'phone': e.phone,
            'has_login': e.user_id is not None, 'can_manage': can_manage, 'can_delete': False,
            'is_active': True if user is None else bool(user.is_active),
            'can_toggle': can_delete and e.user_id is not None}


def _staff_audit(request):
    return Audit(request, 'staff', 'مدیر/مسئول آموزش', label_field='name', branch_field='branch')


def _staff_or_404(db, pk):
    emp = _get_or_404(db, Employee, pk)
    if emp.role not in STAFF_ROLES:
        raise not_found('Employee')
    return emp


def _manager_count(db):
    return len(list(db.scalars(select(Employee.id).where(Employee.role == ROLE_MANAGER, Employee.user_id.is_not(None)))))


def _check_staff_name(value):
    value = re.sub(r'\s+', ' ', (value or '').strip())
    if not 2 <= len(value) <= 60:
        raise FieldError('نام و نام خانوادگی باید بین ۲ تا ۶۰ کاراکتر باشد.')
    if not re.fullmatch(r'[A-Za-z؀-ۿ‌ ]+', value) or re.search(r'[0-9۰-۹٠-٩]', value):
        raise FieldError('نام و نام خانوادگی فقط می‌تواند شامل حروف باشد (بدون عدد و نماد).')
    return value


def _check_staff_role(value):
    if value not in STAFF_ROLES:
        raise FieldError('سمت باید «مدیر کل» یا «مسئول آموزش» باشد.')
    return value


def _validate_staff(db, body, instance=None, partial=False):
    v = Validator(body, partial)
    v.char('name', max_length=150, check=_check_staff_name)
    v.char('role', max_length=50, check=_check_staff_role)
    v.char('branch', required=False, allow_blank=True, max_length=100,
           check=lambda x: _canonical_branch(db, x) if x else '')
    v.char('phone', max_length=20, check=clean_mobile)
    v.char('username', required=False, allow_blank=True)
    v.char('password', required=False, allow_blank=True)
    if 'is_active' in body and not isinstance(body.get('is_active'), bool):
        raise ApiError({'is_active': ['مقدار فعال/غیرفعال نامعتبر است.']}, 400)
    out = v.finish()
    # «مدیر کل» شعبه ندارد؛ «مسئول آموزش» حتماً شعبه‌ی معتبر دارد
    role = out.get('role', instance.role if instance else None)
    if role == ROLE_MANAGER:
        out['branch'] = ''
    elif role == ROLE_OFFICER:
        branch = out.get('branch', instance.branch if instance else '')
        if not branch:
            raise ApiError({'branch': ['برای مسئول آموزش انتخاب شعبه الزامی است.']}, 400)
    return out


@router.get('/staff/')
def staff_list(search: str = '', db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    rows = list(db.scalars(select(Employee).where(Employee.role.in_(STAFF_ROLES)).order_by(Employee.id)))
    if search:
        rows = [r for r in rows if search.lower() in (r.name or '').lower()]
    return [staff_out(p, e, db) for e in rows]


@router.get('/staff/{pk}/access/')
def staff_access_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    return _access_response(_access_target(db, pk))


def _access_target(db, pk):
    emp = _staff_or_404(db, pk)
    if emp.role != ROLE_OFFICER:
        raise detail_error('مدیر کل همیشه به همه‌ی بخش‌ها دسترسی دارد؛ فقط دسترسی «مسئول آموزش» قابل تنظیم است.')
    return emp


def _access_response(emp):
    closed = stored_denied(emp.denied_sections)
    granted = stored_grants(emp.denied_sections)

    def node(n):
        k = n['key']
        on = (k in granted) if k in GRANT_KEYS else (k not in closed)
        return {'key': k, 'label': n['label'], 'enabled': on, 'default_closed': k in GRANT_KEYS,
                'children': [node(c) for c in n['children']]}

    return {'id': emp.id, 'name': emp.name, 'branch': emp.branch,
            'extra_branches': [b for b in (emp.extra_branches if isinstance(emp.extra_branches, list) else [])
                               if isinstance(b, str)],
            'tree': [node(n) for n in TREE]}


@router.post('/staff/{pk}/access/')
def staff_access_post(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal = Depends(require_manager)):
    emp = _access_target(db, pk)
    wanted = body.get('permissions')
    has_extra = 'extra_branches' in body
    if not has_extra and (not isinstance(wanted, dict) or not wanted):
        raise detail_error('فهرست دسترسی‌ها (permissions) ارسال نشده است.')
    if wanted is None:
        wanted = {}
    if not isinstance(wanted, dict):
        raise detail_error('فهرست دسترسی‌ها (permissions) ارسال نشده است.')
    unknown = [k for k in wanted if k not in LABELS]
    if unknown:
        raise detail_error(f'دسترسی نامعتبر: {unknown[0]}')
    # شعب اضافی: هر مورد باید شعبه‌ی موجود باشد؛ شعبه‌ی خودِ مسئول و موارد تکراری نادیده گرفته می‌شوند
    old_extra = [b for b in (emp.extra_branches if isinstance(emp.extra_branches, list) else []) if isinstance(b, str)]
    new_extra = old_extra
    if has_extra:
        raw_list = body.get('extra_branches')
        if not isinstance(raw_list, list) or any(not isinstance(x, str) for x in raw_list):
            raise detail_error('فهرست شعب اضافی (extra_branches) نامعتبر است.')
        new_extra = []
        for raw in raw_list:
            name = canonical_branch_name(db, raw)
            if not name:
                raise detail_error(f'شعبه‌ی «{raw}» وجود ندارد.')
            if same_branch(name, emp.branch) or any(same_branch(name, x) for x in new_extra):
                continue
            new_extra.append(name)
    old_closed = stored_denied(emp.denied_sections)
    old_granted = stored_grants(emp.denied_sections)
    new_closed, new_granted = set(old_closed), set(old_granted)
    for key, enabled in wanted.items():
        if not isinstance(enabled, bool):
            raise detail_error('مقدار هر دسترسی باید «باز» (true) یا «بسته» (false) باشد.')
        if key in GRANT_KEYS:
            (new_granted.add if enabled else new_granted.discard)(key)
        else:
            (new_closed.discard if enabled else new_closed.add)(key)
    if wanted:
        emp.denied_sections = pack(new_closed, new_granted)
    if has_extra:
        emp.extra_branches = new_extra
    db.commit()

    def _state(k, closed, granted):
        return 'بسته' if ((k not in granted) if k in GRANT_KEYS else (k in closed)) else 'باز'

    changes = [
        {'field': PATHS[k], 'old': _state(k, old_closed, old_granted), 'new': _state(k, new_closed, new_granted)}
        for k in ALL_KEYS if _state(k, old_closed, old_granted) != _state(k, new_closed, new_granted)
    ]
    if has_extra and set(old_extra) != set(new_extra):
        changes.append({'field': 'شعب اضافی', 'old': '، '.join(old_extra) or 'ندارد', 'new': '، '.join(new_extra) or 'ندارد'})
    if changes:
        audit_mod.record(
            request, 'staff', 'officer_access_update', f'تغییر دسترسی مسئول آموزش «{emp.name}»',
            target_type='مسئول آموزش', target_id=str(emp.id), target_label=emp.name, branch=emp.branch,
            changes=changes)
    return _access_response(emp)


@router.get('/staff/{pk}/')
def staff_get(pk: str, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    return staff_out(p, _staff_or_404(db, pk))


@router.post('/staff/')
def staff_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                 p: Principal = Depends(require_manager)):
    data = _validate_staff(db, body)
    username = (data.pop('username', '') or '').strip()
    password = data.pop('password', '') or ''
    if not username or not password:
        raise detail_error('نام‌کاربری و رمز عبور برای متصدی جدید الزامی است.')
    _ensure_password_strength(password)
    _ensure_username_format(username)
    _ensure_username(db, username)
    user = create_user(db, username, password, vault=data['role'] not in VAULT_EXCLUDED_ROLES)
    emp = Employee(user_id=user.id, name=data['name'], role=data['role'], branch=data.get('branch', ''),
                   phone=data['phone'])
    db.add(emp)
    db.commit()
    _staff_audit(request).create(emp, 'staff_create', 'ساخت حساب مدیر/مسئول آموزش',
                                 extra_changes=password_change_changes(True))
    return JSONResponse(staff_out(p, emp, db), status_code=201)


def _staff_update(request, pk, body, db, p, partial):
    emp = _staff_or_404(db, pk)
    audit = _staff_audit(request)
    audit.before(emp)
    data = _validate_staff(db, body, instance=emp, partial=partial)
    username = (data.pop('username', '') or '').strip()
    password = data.pop('password', '') or ''
    new_active = body.get('is_active') if isinstance(body.get('is_active'), bool) else None

    if _is_other_manager(p, emp):
        raise forbidden('مدیران آموزش نمی‌توانند اطلاعات یا مجوزهای یکدیگر را تغییر دهند.')
    new_role = data.get('role', emp.role)
    if emp.user_id == p.id and new_role != emp.role:
        raise detail_error('نمی‌توانید سمت حساب خودتان را تغییر دهید.')
    if emp.role == ROLE_MANAGER and emp.user_id is not None and new_role != ROLE_MANAGER and _manager_count(db) <= 1:
        raise detail_error('آخرین مدیر کل را نمی‌شود به مسئول آموزش تغییر داد.')
    if password:
        _ensure_password_strength(password)

    user = db.get(User, emp.user_id) if emp.user_id else None
    if new_active is not None and user is not None and user.is_active != new_active:
        if not new_active and (emp.user_id == p.id):
            raise detail_error('نمی‌توانید حساب کاربری خودتان را غیرفعال کنید.')
        if not new_active and emp.role == ROLE_MANAGER and _manager_count(db) <= 1:
            raise detail_error('آخرین مدیر کل را نمی‌شود غیرفعال کرد.')
        user.is_active = new_active
    if user is not None:
        if username and username != user.username:
            _ensure_username_format(username)
            _ensure_username(db, username, exclude_user_pk=user.id)
            user.username = username
        if password:
            set_user_password(user, password, vault=emp.role not in VAULT_EXCLUDED_ROLES)
    elif username and password:
        _ensure_username(db, username)
        emp.user_id = create_user(db, username, password, vault=emp.role not in VAULT_EXCLUDED_ROLES).id

    for key, value in data.items():
        setattr(emp, key, value)
    db.commit()
    extra = password_change_changes(False) if body.get('password') else []
    audit.update(db, emp, 'staff_update', 'ویرایش اطلاعات مدیر/مسئول آموزش', extra_changes=extra)
    return staff_out(p, emp, db)


@router.put('/staff/{pk}/')
def staff_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
              p: Principal = Depends(require_manager)):
    return _staff_update(request, pk, body, db, p, False)


@router.patch('/staff/{pk}/')
def staff_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                p: Principal = Depends(require_manager)):
    return _staff_update(request, pk, body, db, p, True)


@router.delete('/staff/{pk}/')
def staff_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_manager)):
    raise detail_error('متصدی حذف نمی‌شود؛ به‌جای آن حساب را غیرفعال کنید.')



# ---------------------------------------------------------------------------
# درخواست‌های همکاری مدرس
# ---------------------------------------------------------------------------
def _created_jalali(dt):
    if not dt:
        return ''
    from datetime import timezone
    from ..common import TEHRAN
    local = dt.replace(tzinfo=timezone.utc).astimezone(TEHRAN)
    jy, jm, jd = gregorian_to_jalali(local.year, local.month, local.day)
    return f'{jy:04d}/{jm:02d}/{jd:02d} - {local:%H:%M}'


def applicant_out(request, a: TeacherApplicant):
    return {
        'id': a.id, 'first_name': a.first_name, 'last_name': a.last_name,
        'name': f'{a.first_name} {a.last_name}'.strip(), 'depts': a.depts or [], 'reqtype': a.reqtype or [],
        'regtype': a.regtype, 'branch': a.branch, 'phone': a.phone, 'national_id': a.national_id,
        'education_level': a.education_level, 'father_name': a.father_name, 'birth_date': a.birth_date,
        'address': a.address, 'iban': a.iban, 'iban_bank': bank_of(a.iban),
        'photo': media_url(request, a.photo), 'resume': media_url(request, a.resume),
        'message': a.message, 'status': a.status, 'created_at': iso(a.created_at),
        'created_jalali': _created_jalali(a.created_at),
    }


# نکته: در نسخه‌ی جنگو دکوراتور @audit این بخش به‌اشتباه روی کلاس throttle نشسته بود و در عمل
# ثبت/ویرایش/حذف/تأیید متقاضی در لاگ ثبت نمی‌شد. برای «دقیقاً مثل قبل» بودن همان رفتار حفظ شده؛
# برای روشن‌کردن ثبت لاگ، این مقدار را True کنید.
APPLICANT_AUDIT = True


class _NoAudit:
    """جایگزین Audit وقتی ثبت لاگ خاموش است."""
    def before(self, *a, **k): pass
    def create(self, *a, **k): pass
    def update(self, *a, **k): pass
    def delete(self, *a, **k): pass


def _applicant_audit(request):
    if not APPLICANT_AUDIT:
        return _NoAudit()
    return Audit(request, 'teacher', 'درخواست همکاری مدرس', label_func=lambda o: f'{o.first_name} {o.last_name}',
                 branch_field='branch')


def _check_choice(allowed):
    def check(value):
        if value not in allowed:
            raise FieldError(f'"{value}" یک انتخاب معتبر نیست.')
        return value
    return check


def _nonempty_list(label, allowed=None):
    def check(value):
        value = clean_string_list(value, label, allowed=allowed)
        if not value:
            raise FieldError(f'حداقل یک {"دپارتمان" if allowed is None else "نوع همکاری (حضوری/مجازی)"} را انتخاب کنید.')
        return value
    return check


def _validate_applicant(db, body, partial=False):
    v = Validator(body, partial)
    v.char('first_name', max_length=100)
    v.char('last_name', max_length=100)
    v.string_list('depts', check=_nonempty_list('دپارتمان‌ها'))
    v.string_list('reqtype', check=_nonempty_list('نوع همکاری', allowed=TEACHING_TYPES))
    v.char('regtype', required=False, max_length=10, check=_check_choice(['سایت', 'دستی']), default='دستی')
    v.char('branch', max_length=100, check=lambda x: _canonical_branch(db, x))
    v.char('phone', max_length=15, check=clean_mobile)
    v.char('national_id', max_length=10, check=clean_national_id)
    v.char('education_level', required=False, allow_blank=True, max_length=20,
           check=lambda x: clean_education(_check_choice(EDUCATION_LEVELS)(x)) if x else '')
    v.char('father_name', required=False, allow_blank=True, max_length=100)
    v.char('birth_date', required=False, allow_blank=True, max_length=20, check=clean_birth_date)
    v.char('address', max_length=300)
    v.char('iban', max_length=40, check=lambda x: clean_iban(x, allow_blank=False))
    v.file('photo', required=True, check=check_photo_file)
    v.file('resume', required=True, check=check_resume_file)
    v.char('message', required=False, allow_blank=True)
    return v.finish()


def _apply_applicant(a: TeacherApplicant, data):
    for key, value in data.items():
        if key in ('photo', 'resume'):
            if value is None:
                setattr(a, key, None)
            else:
                sub = 'teacher_applicants/photos/' if key == 'photo' else 'teacher_applicants/resumes/'
                setattr(a, key, save_upload(value, sub))
        else:
            setattr(a, key, value)


def _applicant_or_404(db, p, pk):
    a = _get_or_404(db, TeacherApplicant, pk)
    if not _scope_officer(db, p, [a]):
        raise not_found('TeacherApplicant')
    return a


@router.get('/teacher-applicants/')
def applicants_list(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    rows = list(db.scalars(select(TeacherApplicant).where(TeacherApplicant.status == 'pending')
                           .order_by(TeacherApplicant.created_at.desc(), TeacherApplicant.id.desc())))
    return [applicant_out(request, a) for a in _scope_officer(db, p, rows)]


@router.post('/teacher-applicants/')
def applicants_create(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                      p: Principal | None = Depends(current_principal)):
    # ثبت ناشناس: ۲۰ مورد در ساعت برای هر IP (ثبت توسط مدیر/مسئولِ واردشده معاف است)
    if staff_role(p) is None:
        wait = throttle_hit(('applicant', audit_mod.client_ip(request) or ''), 20, 3600)
        if wait is not None:
            raise throttled_error(wait)
    data = _validate_applicant(db, body)
    own = officer_choose_branch(db, p, data.get('branch'))
    if own:
        data['branch'] = own
    applicant = TeacherApplicant()
    applicant.status = 'pending'
    _apply_applicant(applicant, {k: v for k, v in data.items()})
    db.add(applicant)
    db.commit()
    _applicant_audit(request).create(applicant, 'applicant_create', 'ثبت درخواست همکاری مدرس (فرم عمومی)')
    return JSONResponse(applicant_out(request, applicant), status_code=201)


@router.get('/teacher-applicants/{pk}/')
def applicants_get(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    return applicant_out(request, _applicant_or_404(db, p, pk))


def _applicant_update(request, pk, body, db, p, partial):
    a = _applicant_or_404(db, p, pk)
    audit = _applicant_audit(request)
    audit.before(a)
    data = _validate_applicant(db, body, partial)
    if staff_role(p) == ROLE_OFFICER:
        data.pop('branch', None)          # مسئول آموزش نمی‌تواند متقاضی را به شعبه‌ی دیگری منتقل کند
    _apply_applicant(a, data)
    db.commit()
    audit.update(db, a, 'applicant_update', 'ویرایش درخواست همکاری مدرس')
    return applicant_out(request, a)


@router.put('/teacher-applicants/{pk}/')
def applicants_put(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                   p: Principal = Depends(require_staff)):
    return _applicant_update(request, pk, body, db, p, False)


@router.patch('/teacher-applicants/{pk}/')
def applicants_patch(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                     p: Principal = Depends(require_staff)):
    return _applicant_update(request, pk, body, db, p, True)


@router.delete('/teacher-applicants/{pk}/')
def applicants_delete(pk: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    a = _applicant_or_404(db, p, pk)
    audit = _applicant_audit(request)
    audit.before(a)
    db.delete(a)
    db.commit()
    audit.delete('applicant_delete', 'حذف درخواست همکاری مدرس')
    return _no_content()


@router.post('/teacher-applicants/{pk}/approve/')
def applicants_approve(pk: str, request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                       p: Principal = Depends(require_staff)):
    a = _applicant_or_404(db, p, pk)
    audit = _applicant_audit(request)
    audit.before(a)
    try:
        employee = approve_teacher_applicant(db, a, body.get('username'), body.get('password'))
    except ApprovalError as e:
        db.rollback()
        return JSONResponse({'detail': str(e)}, status_code=400)
    db.commit()
    audit.delete('applicant_approve', 'تأیید درخواست همکاری مدرس و ساخت حساب')
    return {'applicant': applicant_out(request, a), 'employee': _teacher_view(request, p, employee, db)}


# ---------------------------------------------------------------------------
# پروفایل خودِ مدیر/مسئول
# ---------------------------------------------------------------------------
def _profile_employee(db, p):
    emp = db.get(Employee, p.employee.id) if p.employee is not None else None
    if emp is None or emp.role not in STAFF_ROLES:
        return None
    return emp


def _profile_out(db, emp):
    user = db.get(User, emp.user_id)
    return {'name': emp.name, 'phone': emp.phone, 'username': user.username, 'role': emp.role, 'branch': emp.branch}


@router.get('/my-profile/')
def my_profile_get(db: Session = Depends(get_db), p: Principal = Depends(require_staff)):
    emp = _profile_employee(db, p)
    if emp is None:
        return JSONResponse({'detail': 'حساب شما به نیروی انسانی وصل نیست.'}, status_code=404)
    return _profile_out(db, emp)


@router.patch('/my-profile/')
def my_profile_patch(request: Request, body: Body = Depends(read_body), db: Session = Depends(get_db),
                     p: Principal = Depends(require_staff)):
    emp = _profile_employee(db, p)
    if emp is None:
        return JSONResponse({'detail': 'حساب شما به نیروی انسانی وصل نیست.'}, status_code=404)
    user = db.get(User, emp.user_id)

    def bad(msg):
        return JSONResponse({'detail': msg}, status_code=400)

    changes = []
    if 'name' in body.data:
        name = str(body.get('name') or '').strip()
        if not name:
            return bad('نام و نام‌خانوادگی نمی‌تواند خالی باشد.')
        if name != emp.name:
            changes.append({'field': 'نام و نام‌خانوادگی', 'old': emp.name, 'new': name})
            emp.name = name
    if 'phone' in body.data:
        phone = str(body.get('phone') or '').strip()
        if not phone:
            return bad('شماره تماس نمی‌تواند خالی باشد.')
        if not re.fullmatch(r'0\d{10}', phone):
            return bad('شماره تماس باید ۱۱ رقم و با صفر شروع شود.')
        if phone != emp.phone:
            changes.append({'field': 'شماره تماس', 'old': emp.phone, 'new': phone})
            emp.phone = phone
    username = str(body.get('username') or '').strip()
    if username and username != user.username:
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
            return bad('نام کاربری فقط می‌تواند شامل حروف/رقم انگلیسی و . _ - باشد.')
        try:
            ensure_username_available(db, username, exclude_user_pk=emp.user_id)
        except ApprovalError as error:
            return bad(str(error))
        changes.append({'field': 'نام کاربری', 'old': user.username, 'new': username})
        user.username = username
    password = body.get('password') or ''
    if password:
        if len(password) < 6:
            return bad('رمز عبور باید حداقل ۶ کاراکتر باشد.')
        set_user_password(user, password, vault=emp.role not in VAULT_EXCLUDED_ROLES)
        changes.append({'field': 'رمز عبور', 'old': '', 'new': 'تغییر کرد'})
    if not changes:
        return bad('تغییری برای ذخیره وجود ندارد.')
    db.commit()
    audit_mod.record(request, 'staff', 'self_profile_update', f'ویرایش اطلاعات حساب خود: {emp.name}',
                     target_type='حساب', target_label=emp.name, branch=emp.branch, changes=changes)
    return _profile_out(db, emp)
