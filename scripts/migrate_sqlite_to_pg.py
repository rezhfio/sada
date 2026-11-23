# -*- coding: utf-8 -*-
"""
انتقال داده از db.sqlite3 (جنگو) به PostgreSQL.

استفاده:
    python scripts/migrate_sqlite_to_pg.py /مسیر/db.sqlite3
قبل از اجرا PostgreSQL باید بالا باشد و DATABASE_URL در .env درست باشد.
اسکریپت جدول‌ها را می‌سازد (اگر نباشند) و داده‌ی قبلی PostgreSQL را پاک و دوباره پر می‌کند.
"""
import datetime
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import Boolean, Date, DateTime, JSON, text  # noqa: E402

from app.db import engine  # noqa: E402
from app.models import Base  # noqa: E402


def conv(col, v):
    """تبدیل مقدار SQLite به نوع ستون PostgreSQL."""
    if v is None:
        return None
    t = col.type
    if isinstance(t, Boolean):
        return bool(v)
    if isinstance(t, JSON):
        if isinstance(v, (bytes, str)):
            try:
                return json.loads(v)
            except ValueError:
                return v
        return v
    if isinstance(t, DateTime) and isinstance(v, str):
        return datetime.datetime.fromisoformat(v.replace('Z', '+00:00')).replace(tzinfo=None)
    if isinstance(t, Date) and isinstance(v, str):
        return datetime.date.fromisoformat(v[:10])
    return v


def main(path):
    src = sqlite3.connect(path)
    src.row_factory = sqlite3.Row
    have = {r[0] for r in src.execute("select name from sqlite_master where type='table'")}
    # جدول‌ها از نو ساخته می‌شوند (کلیدهای خارجی با رفتار حذفِ درست)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    tables = Base.metadata.sorted_tables
    with engine.begin() as cx:
        # پاک‌سازی به ترتیب معکوس وابستگی
        for t in reversed(tables):
            cx.execute(t.delete())
        for t in tables:
            if t.name not in have:
                print(f'  - {t.name}: در SQLite نیست، رد شد')
                continue
            cols = {c.name: c for c in t.columns}
            cur = src.execute(f'select * from "{t.name}"')
            names = [d[0] for d in cur.description if d[0] in cols]
            rows = [{n: conv(cols[n], r[n]) for n in names} for r in cur.fetchall()]
            for i in range(0, len(rows), 500):
                cx.execute(t.insert(), rows[i:i + 500])
            print(f'  ✓ {t.name}: {len(rows)} ردیف')
        # تنظیم دوباره‌ی شمارنده‌ی id (sequence) هر جدول
        for t in tables:
            pk = [c for c in t.primary_key.columns]
            if len(pk) == 1 and pk[0].autoincrement is not False and pk[0].type.python_type is int:
                cx.execute(text(
                    f"select setval(pg_get_serial_sequence('\"{t.name}\"', '{pk[0].name}'), "
                    f"coalesce((select max(\"{pk[0].name}\") from \"{t.name}\"), 0) + 1, false)"))
    # ثبت نسخه‌ی مایگریشن: از این به بعد تغییر ساختار جدول‌ها فقط با Alembic انجام می‌شود
    from alembic import command
    from alembic.config import Config
    # بدون خواندن alembic.ini (تا مشکل کدگذاری ویندوز پیش نیاید) فقط مسیر پوشه‌ی alembic داده می‌شود
    cfg = Config()
    cfg.set_main_option('script_location', str(Path(__file__).resolve().parent.parent / 'alembic'))
    command.stamp(cfg, 'head')
    print('انتقال تمام شد (نسخه‌ی Alembic ثبت شد).')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit('مسیر فایل db.sqlite3 را بدهید.')
    main(sys.argv[1])
