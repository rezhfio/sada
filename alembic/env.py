# -*- coding: utf-8 -*-
"""محیط Alembic: مدل‌ها را از app.models می‌خواند و به DATABASE_URL فایل .env وصل می‌شود."""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.config import DATABASE_URL
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# جدول‌هایی که Alembic باید با آن‌ها مقایسه کند
target_metadata = Base.metadata


def run_migrations_offline():
    """حالت آفلاین: فقط متن SQL می‌سازد و به دیتابیس وصل نمی‌شود."""
    context.configure(url=DATABASE_URL, target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """حالت عادی: به دیتابیس وصل می‌شود و مایگریشن‌ها را اجرا می‌کند."""
    engine = create_engine(DATABASE_URL)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
