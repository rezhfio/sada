"""remove legacy super admin accounts and flags

حساب‌های «مدیر سیستم» قدیمی (is_superuser / is_staff) که پروفایل نیروی انسانی یا دانش‌پژوه ندارند حذف،
نام و نام کاربری‌شان از لاگ‌ها پاک و دو ستون مربوط برداشته می‌شود. دسترسی مدیریتی از این پس فقط از روی
«سمت» در نیروی انسانی تعیین می‌شود.

حذف حساب‌ها برگشت‌پذیر نیست؛ قبل از اجرا از دیتابیس پشتیبان بگیرید.

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

_MANAGER = 'مدیر کل'
_OLD_ROLE = 'مدیر سیستم'
_GONE = 'حساب حذف‌شده'


def _rows(conn, sql, **params):
    return conn.execute(sa.text(sql), params).mappings().all()


def _run(conn, sql, **params):
    conn.execute(sa.text(sql), params)


def _keep_one_manager(conn, admins, employee_ids):
    """اگر هیچ «مدیر کل» دیگری با حساب فعال نیست، یکی از حساب‌ها به مدیر کل معمولی تبدیل می‌شود (کسی پشت در نماند)."""
    has_manager = _rows(conn, 'SELECT 1 FROM core_employee e JOIN auth_user u ON u.id = e.user_id '
                              'WHERE e.role = :role AND u.is_active LIMIT 1', role=_MANAGER)
    if has_manager:
        return
    candidates = [a for a in admins if a['is_superuser'] and a['is_active'] and a['id'] not in employee_ids]
    if not candidates:
        raise RuntimeError('هیچ «مدیر کل» فعالی در نیروی انسانی نیست؛ پیش از اجرای این migration یک مدیر کل بسازید.')
    chosen = max(candidates, key=lambda a: (a['last_login'] is not None, str(a['last_login']), -a['id']))
    name = f"{chosen['first_name']} {chosen['last_name']}".strip() or _MANAGER
    _run(conn, 'INSERT INTO core_employee (user_id, name, role, branch, phone, depts, reqtype, denied_sections, '
               'address, birth_date, education_level, father_name, national_id, iban) VALUES '
               "(:uid, :name, :role, '', '', '[]', '[]', '[]', '', '', '', '', '', '')",
         uid=chosen['id'], name=name, role=_MANAGER)
    employee_ids.add(chosen['id'])
    print(f"\n!! هیچ مدیر کل دیگری وجود نداشت؛ حساب «{chosen['username']}» به «{_MANAGER}» معمولی تبدیل شد (رمز تغییر نکرد).\n"
          '   بعد از ورود، از «حساب کاربری من» نام و نام کاربری آن را عوض کنید.\n')


def upgrade():
    conn = op.get_bind()
    admins = _rows(conn, 'SELECT id, username, first_name, last_name, is_superuser, is_active, last_login '
                         'FROM auth_user WHERE is_superuser OR is_staff ORDER BY id')
    if admins:
        employee_ids = {r['user_id'] for r in _rows(conn, 'SELECT user_id FROM core_employee WHERE user_id IS NOT NULL')}
        member_ids = {r['user_id'] for r in _rows(conn, 'SELECT user_id FROM members_member')}
        _keep_one_manager(conn, admins, employee_ids)
        removed = [a for a in admins if a['id'] not in employee_ids and a['id'] not in member_ids]

        for a in removed:
            username = a['username']
            full = f"{a['first_name']} {a['last_name']}".strip() or username
            # لاگ‌ها می‌مانند، فقط نام و نام کاربری پاک می‌شود
            for shown in {full, username}:
                _run(conn, 'UPDATE logs_auditlog SET summary = replace(summary, :old, :new) '
                           'WHERE (actor_id = :uid OR lower(identifier) = lower(:username) OR target_label = :label) '
                           'AND summary LIKE :like',
                     old=f'«{shown}»', new=f'«{_GONE}»', uid=a['id'], username=username,
                     label=f'{full} ({_OLD_ROLE})', like=f'%«{shown}»%')
            _run(conn, "UPDATE logs_auditlog SET actor_name = :gone, actor_role = '' WHERE actor_id = :uid",
                 gone=_GONE, uid=a['id'])
            _run(conn, "UPDATE logs_auditlog SET identifier = '' WHERE lower(identifier) = lower(:username)",
                 username=username)
            _run(conn, 'UPDATE logs_auditlog SET target_label = :gone WHERE target_label IN (:l1, :l2)',
                 gone=_GONE, l1=f'{full} ({_OLD_ROLE})', l2=f'{username} ({_OLD_ROLE})')
            _run(conn, 'DELETE FROM logs_loginthrottle WHERE key IN (:k1, :k2)',
                 k1=f"user:{a['id']}", k2=f'unknown:{username.lower()}')
            _run(conn, 'DELETE FROM auth_user WHERE id = :uid', uid=a['id'])

        if removed:
            print(f'\nحساب‌های مدیر سیستم حذف شدند: {len(removed)} مورد\n')

    # حساب‌هایی که می‌مانند (پروفایل دارند): در لاگ‌ها سمت فعلی‌شان جای «مدیر سیستم» می‌نشیند
    kept = _rows(conn, 'SELECT u.id, u.username, u.first_name, u.last_name, e.role FROM auth_user u '
                       'JOIN core_employee e ON e.user_id = u.id')
    for a in kept:
        full = f"{a['first_name']} {a['last_name']}".strip() or a['username']
        _run(conn, 'UPDATE logs_auditlog SET actor_role = :role WHERE actor_id = :uid AND actor_role = :old',
             role=a['role'], uid=a['id'], old=_OLD_ROLE)
        for shown in {full, a['username']}:
            _run(conn, 'UPDATE logs_auditlog SET target_label = :new WHERE target_label = :label',
                 new=f"{shown} ({a['role']})", label=f'{shown} ({_OLD_ROLE})')

    # رویدادهای قدیمیِ باقی‌مانده با سمت «مدیر سیستم» (حتی از حساب‌هایی که قبلاً حذف شده‌اند)
    _run(conn, "UPDATE logs_auditlog SET actor_name = :gone, actor_role = '' WHERE actor_role = :old",
         gone=_GONE, old=_OLD_ROLE)
    _run(conn, 'UPDATE logs_auditlog SET target_label = :gone WHERE target_label LIKE :like',
         gone=_GONE, like=f'%({_OLD_ROLE})')

    op.drop_column('auth_user', 'is_superuser')
    op.drop_column('auth_user', 'is_staff')


def downgrade():
    # فقط ستون‌ها برمی‌گردند؛ حساب‌های حذف‌شده برنمی‌گردند
    for col in ('is_superuser', 'is_staff'):
        op.add_column('auth_user', sa.Column(col, sa.Boolean(), nullable=False, server_default=sa.false()))
