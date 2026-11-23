# -*- coding: utf-8 -*-
"""
هماهنگ‌سازیِ «نام شعبه» بین جدول‌ها (شعبه در جدول‌های مختلف «متن» است، نه کلید خارجی).
با تغییر نام شعبه همه‌ی ارجاع‌ها به‌روز و با حذفش اطلاعات شعبه حذف می‌شود.
مقایسه‌ها با نام یکدست‌شده (ی/ک، نیم‌فاصله، فاصله‌ی اضافه) است.
حذف‌های زنجیره‌ای (کلاس ← ثبت‌نام‌ها و ...) را خودِ PostgreSQL با ON DELETE انجام می‌دهد.
"""
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .models import Base, Employee, TeacherApplicant
from .permissions import ROLE_MANAGER, ROLE_OFFICER, ROLE_TEACHER, same_branch

# جدول‌هایی که عمداً دست‌نخورده می‌مانند (لاگ فقط‌اضافه‌شونده است)
SKIPPED_TABLES = {'logs_auditlog'}

TABLES = {t.name: t for t in Base.metadata.sorted_tables}


def branch_tables():
    """جدول‌هایی که ستون متنی «branch» دارند (به‌جز SKIPPED_TABLES)."""
    return [t for t in Base.metadata.sorted_tables if 'branch' in t.columns and t.name not in SKIPPED_TABLES]


def matching_values(db: Session, table, branch_name):
    col = table.c.branch
    values = db.scalars(select(col).distinct())
    return [v for v in values if same_branch(v, branch_name)]


def rename_branch_references(db: Session, old_name, new_name):
    """نام شعبه را در همه‌ی رکوردهای مرتبط عوض می‌کند. خروجی: {نام جدول: تعداد}."""
    counts = {}
    for t in branch_tables():
        values = matching_values(db, t, old_name)
        if not values:
            continue
        res = db.execute(update(t).where(t.c.branch.in_(values)).values(branch=new_name))
        if res.rowcount:
            counts[t.name] = res.rowcount
    return counts


def employees_of_branch(db: Session, branch_name):
    return [e for e in db.scalars(select(Employee)) if same_branch(e.branch, branch_name)]


def _count(db, table_name, branch_name):
    t = TABLES[table_name]
    total = 0
    for v in matching_values(db, t, branch_name):
        total += db.scalar(select(func.count()).select_from(t).where(t.c.branch == v)) or 0
    return total


def branch_impact(db: Session, branch_name):
    people = employees_of_branch(db, branch_name)
    return {
        'managers': sum(1 for e in people if e.role == ROLE_MANAGER),
        'officers': sum(1 for e in people if e.role == ROLE_OFFICER),
        'teachers': sum(1 for e in people if e.role == ROLE_TEACHER),
        'classes': _count(db, 'class_management_class', branch_name),
        'seminars': _count(db, 'class_management_seminar', branch_name),
        'lessons': _count(db, 'class_management_lesson', branch_name),
        'departments': _count(db, 'class_management_branchdepartment', branch_name),
        'members': _count(db, 'members_member', branch_name),
        'applicants': _count(db, 'core_teacherapplicant', branch_name),
        'feedback': _count(db, 'feedback_feedback', branch_name),
    }


def _delete_matching(db, table_name, branch_name):
    t = TABLES[table_name]
    values = matching_values(db, t, branch_name)
    if not values:
        return 0
    return db.execute(delete(t).where(t.c.branch.in_(values))).rowcount or 0


# عنوان فارسی جدول‌های «جاروی عمومی» برای متن لاگ
_OTHER_TITLES = {
    'class_management_announcement': 'اطلاعیه',
    'academic_calendar_termbranchaccess': 'دسترسی دوره به شعبه',
    'finance_feesheet': 'برگه‌ی حق‌التدریس',
    'class_management_preregistration': 'پیش‌ثبت‌نام',
    'feedback_generalsurveyresponse': 'پاسخ نظرسنجی کلی',
}
_HANDLED = {
    'class_management_class', 'class_management_seminar', 'class_management_lesson',
    'class_management_branchdepartment', 'members_member', 'core_teacherapplicant', 'feedback_feedback',
    'feedback_classsurveyresponse', 'core_employee', 'class_management_placementattempt', 'class_management_enrollment',
}


def delete_branch_data(db: Session, branch_name):
    """
    اطلاعات «خودِ شعبه» را حذف می‌کند (به‌جز نیروهای انسانی که جداگانه حذف می‌شوند): کلاس‌ها، سمینارها،
    درس‌ها، دپارتمان‌های شعبه، درخواست‌های همکاری و انتقادات + جدول‌های دیگر با ستون شعبه.
    اعضا (دانش‌پژوهان)، ثبت‌نام‌ها، لاگ دست‌نخورده می‌مانند. خروجی: {عنوان فارسی: تعداد}.
    """
    counts = {}

    def add(title, number):
        if number:
            counts[title] = counts.get(title, 0) + number

    # قبل از حذف کلاس‌ها، «نسخه‌ی ثابت» اطلاعات کلاس روی ثبت‌نام‌هایشان ذخیره می‌شود
    class_table = TABLES['class_management_class']
    class_values = matching_values(db, class_table, branch_name)
    if class_values:
        from .enroll_snapshot import keep_before_class_delete
        keep_before_class_delete(db, db.scalars(select(class_table.c.id).where(class_table.c.branch.in_(class_values))).all())
    add('کلاس', _delete_matching(db, 'class_management_class', branch_name))
    add('سمینار', _delete_matching(db, 'class_management_seminar', branch_name))
    add('درس', _delete_matching(db, 'class_management_lesson', branch_name))
    add('دپارتمان شعبه', _delete_matching(db, 'class_management_branchdepartment', branch_name))
    add('درخواست همکاری مدرس', _delete_matching(db, 'core_teacherapplicant', branch_name))
    add('انتقاد/پیشنهاد', _delete_matching(db, 'feedback_feedback', branch_name))
    for t in branch_tables():
        if t.name not in _HANDLED:
            add(_OTHER_TITLES.get(t.name, t.name), _delete_matching(db, t.name, branch_name))
    return counts
