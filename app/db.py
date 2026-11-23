# -*- coding: utf-8 -*-
"""اتصال به PostgreSQL و ساخت نشست دیتابیس برای هر درخواست."""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    """وابستگی FastAPI: یک نشست دیتابیس می‌دهد و بعد از پایان درخواست می‌بندد."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
