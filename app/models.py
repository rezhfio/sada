# -*- coding: utf-8 -*-
"""
مدل‌های SQLAlchemy — همان جدول‌ها و ستون‌های اپ جنگوی قبلی (نام جدول‌ها ثابت مانده)
تا داده‌ی فعلی بدون تغییر ساختار به PostgreSQL منتقل شود.
(این فایل با ابزار خودکار ساخته شده؛ تغییر دستی فقط در صورت نیاز.)
"""
from typing import Any, Optional
import datetime

from sqlalchemy import true as sa_true
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now():
    """زمان فعلی UTC بدون منطقه‌ی زمانی (همان قالبی که جنگو در دیتابیس ذخیره می‌کرد)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class AcademicTerm(Base):
    __tablename__ = 'academic_calendar_academicterm'
    __table_args__ = (
        CheckConstraint('"order" >= 0'),
        CheckConstraint('"year" >= 0'),
        Index('academic_calendar_academicterm_year_order_e5f4c924_uniq', 'year', 'order', unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    year: Mapped[int] = mapped_column(Integer, nullable=False, info={'label': 'سال (شمسی)', 'pos': 1})
    order: Mapped[int] = mapped_column(Integer, nullable=False, info={'label': 'شماره\u200cی دوره در سال', 'pos': 2})
    registration: Mapped[Any] = mapped_column(JSON, nullable=False, info={'label': 'بازه\u200cی ثبت\u200cنام', 'pos': 3})
    classes: Mapped[Any] = mapped_column(JSON, nullable=False, info={'label': 'بازه\u200cی برگزاری کلاس', 'pos': 4})
    move: Mapped[Any] = mapped_column(JSON, nullable=False, info={'label': 'بازه\u200cی جابه\u200cجایی', 'pos': 5})
    exam: Mapped[Any] = mapped_column(JSON, nullable=False, info={'label': 'بازه\u200cی آزمون نهایی', 'pos': 6})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'فعال', 'pos': 7})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 8, 'auto': True})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'updated at', 'pos': 9, 'auto': True})



class CalendarDocument(Base):
    __tablename__ = 'academic_calendar_calendardocument'
    __table_args__ = (
        CheckConstraint('"year" >= 0'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    year: Mapped[int] = mapped_column(Integer, nullable=False, unique=True, info={'label': 'سال (شمسی)', 'pos': 1})
    pdf: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'فایل PDF', 'pos': 2, 'upload_to': 'calendar_pdfs/'})
    uploaded_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'زمان آپلود', 'pos': 3, 'auto': True})


class User(Base):
    __tablename__ = 'auth_user'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    password: Mapped[str] = mapped_column(String(128), nullable=False, default='', info={'label': 'گذرواژه', 'pos': 1})
    username: Mapped[str] = mapped_column(String(150), nullable=False, default='', unique=True, info={'label': 'نام کاربری', 'pos': 4})
    last_name: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'نام خانوادگی', 'pos': 6})
    email: Mapped[str] = mapped_column(String(254), nullable=False, default='', info={'label': 'آدرس ایمیل', 'pos': 7})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'فعال', 'pos': 9})
    date_joined: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ پیوستن', 'pos': 10})
    first_name: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'نام', 'pos': 5})
    last_login: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'آخرین ورود', 'pos': 2})
    # نسخه‌ی رمزنگاری‌شده‌ی رمز (فقط کارکنان غیر مدیر کل) تا مدیر کل بتواند ببیند
    password_vault: Mapped[Optional[str]] = mapped_column(Text, info={'label': 'نسخه‌ی قابل‌نمایش رمز', 'pos': 11})



class Announcement(Base):
    __tablename__ = 'class_management_announcement'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    title: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'عنوان', 'pos': 1})
    text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن اطلاعیه', 'pos': 2})
    branch: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شعبه', 'pos': 3})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 4, 'auto': True})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'updated at', 'pos': 5, 'auto': True})


class Department(Base):
    __tablename__ = 'class_management_department'
    __table_args__ = (
        UniqueConstraint('name', 'class_type', name='unique_department_name_per_type'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام دپارتمان', 'pos': 1})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='حضوری', info={'label': 'نوع برگزاری', 'pos': 2})
    placement_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'آزمون تعیین سطح دارد', 'pos': 3})



class NotificationBatch(Base):
    __tablename__ = 'class_management_notificationbatch'
    __table_args__ = (
        CheckConstraint('"recipients_count" >= 0'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    title: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'عنوان', 'pos': 1})
    text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن', 'pos': 2})
    audience: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'مخاطب', 'pos': 3})
    branch_scope: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شعبه\u200cی ارسال\u200cکننده', 'pos': 4})
    created_by: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'ارسال\u200cکننده', 'pos': 5})
    recipients_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد گیرندگان', 'pos': 6})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 7, 'auto': True})



class SiteSettings(Base):
    __tablename__ = 'class_management_sitesettings'
    __table_args__ = (
        CheckConstraint('"slide_interval" >= 0'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    registration_mode: Mapped[str] = mapped_column(String(10), nullable=False, default='auto', info={'label': 'وضعیت دسترسی همگان به ثبت\u200cنام', 'pos': 1})
    feedback_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'بخش انتقادات و پیشنهادات در سایت فعال است', 'pos': 2})
    slide_autoplay: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'پخش خودکار اسلاید شو', 'pos': 3})
    slide_effect: Mapped[str] = mapped_column(String(10), nullable=False, default='slide', info={'label': 'افکت انتقال', 'pos': 5})
    slide_interval: Mapped[int] = mapped_column(Integer, nullable=False, default=5, info={'label': 'مدت نمایش هر اسلاید (ثانیه)', 'pos': 4})
    slide_show_arrows: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'نمایش فلش\u200cها', 'pos': 6})
    slide_show_dots: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'نمایش نقطه\u200cهای پایین', 'pos': 7})
    rules_text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'قوانین و مقررات', 'pos': 8})
    rules_updated_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'آخرین ویرایش قوانین', 'pos': 9})


class Slide(Base):
    __tablename__ = 'class_management_slide'
    __table_args__ = (
        CheckConstraint('"order" >= 0'),
        CheckConstraint('"overlay" >= 0'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    title: Mapped[str] = mapped_column(String(120), nullable=False, default='', info={'label': 'عنوان', 'pos': 1})
    subtitle: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'زیرعنوان', 'pos': 2})
    image: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'تصویر (دسکتاپ)', 'pos': 3})
    alt_text: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'متن جایگزین تصویر', 'pos': 6})
    button_text: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'متن دکمه', 'pos': 7})
    link_url: Mapped[str] = mapped_column(String(500), nullable=False, default='', info={'label': 'لینک', 'pos': 8})
    open_new_tab: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'باز شدن در تب جدید', 'pos': 9})
    text_position: Mapped[str] = mapped_column(String(10), nullable=False, default='right', info={'label': 'جایگاه متن', 'pos': 10})
    text_color: Mapped[str] = mapped_column(String(10), nullable=False, default='light', info={'label': 'رنگ متن', 'pos': 11})
    overlay: Mapped[int] = mapped_column(Integer, nullable=False, default=35, info={'label': 'تیرگی روی تصویر (۰ تا ۸۰ درصد)', 'pos': 12})
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'ترتیب', 'pos': 13})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'فعال', 'pos': 14})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 17, 'auto': True})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'updated at', 'pos': 18, 'auto': True})
    dept_key: Mapped[str] = mapped_column(String(30), nullable=False, default='', info={'label': 'دپارتمان', 'pos': 4})
    mobile_image: Mapped[Optional[str]] = mapped_column(String(100), info={'label': 'تصویر موبایل (اختیاری)', 'pos': 5})
    start_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'شروع نمایش', 'pos': 15})
    end_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'پایان نمایش', 'pos': 16})


class Branch(Base):
    __tablename__ = 'core_branch'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(150), nullable=False, default='', unique=True, info={'label': 'نام شعبه', 'pos': 1})
    address: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'آدرس', 'pos': 3})
    phone: Mapped[str] = mapped_column(String(30), nullable=False, default='', info={'label': 'شماره تلفن', 'pos': 4})
    province: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'استان', 'pos': 2})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true(), info={'label': 'فعال', 'pos': 5})


class TeacherApplicant(Base):
    __tablename__ = 'core_teacherapplicant'
    __table_args__ = (
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    first_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام', 'pos': 1})
    last_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام خانوادگی', 'pos': 2})
    depts: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'دپارتمان\u200cها', 'pos': 8})
    regtype: Mapped[str] = mapped_column(String(10), nullable=False, default='دستی', info={'label': 'منبع ثبت', 'pos': 10})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 11})
    phone: Mapped[str] = mapped_column(String(15), nullable=False, default='', info={'label': 'شماره تماس', 'pos': 12})
    address: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'آدرس', 'pos': 13})
    message: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'توضیحات متقاضی', 'pos': 16})
    status: Mapped[str] = mapped_column(String(10), nullable=False, default='pending', info={'label': 'وضعیت', 'pos': 17})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ثبت', 'pos': 18, 'auto': True})
    reqtype: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'نوع همکاری درخواستی', 'pos': 9})
    education_level: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'میزان تحصیلات', 'pos': 4})
    national_id: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'کد ملی', 'pos': 3})
    birth_date: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'تاریخ تولد', 'pos': 7})
    father_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام پدر', 'pos': 5})
    iban: Mapped[str] = mapped_column(String(26), nullable=False, default='', info={'label': 'شماره شبا', 'pos': 6})
    photo: Mapped[Optional[str]] = mapped_column(String(100), info={'label': 'عکس', 'pos': 14, 'upload_to': 'teacher_applicants/photos/'})
    resume: Mapped[Optional[str]] = mapped_column(String(100), info={'label': 'رزومه', 'pos': 15, 'upload_to': 'teacher_applicants/resumes/'})


class ClassSurvey(Base):
    __tablename__ = 'feedback_classsurvey'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    title: Mapped[str] = mapped_column(String(200), nullable=False, default='نظرسنجی پایان دوره', info={'label': 'عنوان نظرسنجی', 'pos': 1})
    description: Mapped[str] = mapped_column(Text, nullable=False, default='لطفاً پیش از دریافت مدرک، به این پرسش\u200cها پاسخ دهید. نظر شما به بهبود کلاس\u200cها کمک می\u200cکند.', info={'label': 'توضیحات', 'pos': 2})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'آخرین ویرایش', 'pos': 3, 'auto': True})



class GeneralSurvey(Base):
    __tablename__ = 'feedback_generalsurvey'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    title: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'عنوان', 'pos': 1})
    description: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'توضیحات', 'pos': 2})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'فعال', 'pos': 3})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ایجاد', 'pos': 4, 'auto': True})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'آخرین ویرایش', 'pos': 5, 'auto': True})



class LoginThrottle(Base):
    __tablename__ = 'logs_loginthrottle'
    __table_args__ = (
        CheckConstraint('"fail_count" >= 0'),
        Index('logs_loginthrottle_last_attempt_at_be5d868d', 'last_attempt_at'),
        Index('logs_loginthrottle_locked_until_dcc71233', 'locked_until'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    key: Mapped[str] = mapped_column(String(170), nullable=False, default='', unique=True, info={'label': 'کلید حساب', 'pos': 1})
    fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد تلاش ناموفق', 'pos': 2})
    last_attempt_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, info={'label': 'آخرین تلاش', 'pos': 5})
    known: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'حساب واقعی است', 'pos': 6})
    window_started_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'شروع بازه\u200cی شمارش', 'pos': 3})
    locked_until: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'مسدود تا', 'pos': 4})


class TermBranchAccess(Base):
    __tablename__ = 'academic_calendar_termbranchaccess'
    __table_args__ = (
        Index('academic_calendar_termbranchaccess_term_id_9a0599fe', 'term_id'),
        Index('academic_calendar_termbranchaccess_term_id_branch_e3658eec_uniq', 'term_id', 'branch', unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    branch: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شعبه', 'pos': 2})
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'فعال', 'pos': 3})
    term_id: Mapped[int] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='CASCADE'), nullable=False, info={'label': 'term', 'pos': 1})



class BranchDepartment(Base):
    __tablename__ = 'class_management_branchdepartment'
    __table_args__ = (
        Index('class_management_branchdepartment_branch_departmen_25158082', 'branch', 'department_id', unique=True),
        Index('class_management_branchdepartment_department_id_d9a84d09', 'department_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 1})
    department_id: Mapped[int] = mapped_column(ForeignKey('class_management_department.id', ondelete='CASCADE'), nullable=False, info={'label': 'department', 'pos': 2})



class Lesson(Base):
    __tablename__ = 'class_management_lesson'
    __table_args__ = (
        CheckConstraint('"sessions" >= 0'),
        Index('class_management_lesson_department_id_5c409cfd', 'department_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام درس', 'pos': 1})
    description: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'توضیحات', 'pos': 6})
    department_id: Mapped[int] = mapped_column(ForeignKey('class_management_department.id', ondelete='CASCADE'), nullable=False, info={'label': 'department', 'pos': 2})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 4})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='حضوری', info={'label': 'نوع برگزاری', 'pos': 3})
    no_certificate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'عدم ارائه\u200cی گواهینامه', 'pos': 7})
    sessions: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'تعداد جلسات', 'pos': 5})



class TermEnrollmentLimit(Base):
    __tablename__ = 'class_management_termenrollmentlimit'
    __table_args__ = (
        CheckConstraint('"in_person" >= 0'),
        CheckConstraint('"seminar" >= 0'),
        CheckConstraint('"total" >= 0'),
        CheckConstraint('"virtual" >= 0'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    in_person: Mapped[int] = mapped_column(Integer, nullable=False, default=1, info={'label': 'دفعات ثبت\u200cنام حضوری', 'pos': 2})
    virtual: Mapped[int] = mapped_column(Integer, nullable=False, default=1, info={'label': 'دفعات ثبت\u200cنام مجازی', 'pos': 3})
    seminar: Mapped[int] = mapped_column(Integer, nullable=False, default=1, info={'label': 'دفعات ثبت\u200cنام سمینار و کارگاه', 'pos': 4})
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=3, info={'label': 'دفعات ثبت\u200cنام کل', 'pos': 5})
    term_id: Mapped[int] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='CASCADE'), nullable=False, unique=True, info={'label': 'دوره', 'pos': 1})



class Employee(Base):
    __tablename__ = 'core_employee'
    __table_args__ = (
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'نام و نام خانوادگی', 'pos': 2})
    role: Mapped[str] = mapped_column(String(50), nullable=False, default='', info={'label': 'سمت', 'pos': 3})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 7})
    phone: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'شماره تماس', 'pos': 8})
    depts: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'دپارتمان\u200cها', 'pos': 4})
    address: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'آدرس', 'pos': 14})
    birth_date: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'تاریخ تولد', 'pos': 12})
    education_level: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'میزان تحصیلات', 'pos': 13})
    father_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام پدر', 'pos': 10})
    national_id: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'کد ملی', 'pos': 9})
    reqtype: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'نوع تدریس', 'pos': 5})
    denied_sections: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'بخش\u200cهای بسته\u200cشده', 'pos': 6})
    iban: Mapped[str] = mapped_column(String(26), nullable=False, default='', info={'label': 'شماره شبا', 'pos': 11})
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey('auth_user.id', ondelete='SET NULL'), unique=True, info={'label': 'حساب کاربری (ورود به سایت)', 'pos': 1})
    photo: Mapped[Optional[str]] = mapped_column(String(100), info={'label': 'عکس', 'pos': 15, 'upload_to': 'employee_photos/'})
    resume: Mapped[Optional[str]] = mapped_column(String(100), info={'label': 'رزومه', 'pos': 16, 'upload_to': 'employee_resumes/'})
    extra_branches: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'شعب اضافی مسئول آموزش', 'pos': 17})



class GeneralSurveyQuestion(Base):
    __tablename__ = 'feedback_generalsurveyquestion'
    __table_args__ = (
        CheckConstraint('"order" >= 0'),
        Index('feedback_generalsurveyquestion_survey_id_2a870bb8', 'survey_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    text: Mapped[str] = mapped_column(String(500), nullable=False, default='', info={'label': 'متن سؤال', 'pos': 2})
    kind: Mapped[str] = mapped_column(String(6), nullable=False, default='choice', info={'label': 'نوع', 'pos': 3})
    options: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'گزینه\u200cها', 'pos': 4})
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'ترتیب', 'pos': 5})
    survey_id: Mapped[int] = mapped_column(ForeignKey('feedback_generalsurvey.id', ondelete='CASCADE'), nullable=False, info={'label': 'survey', 'pos': 1})



class FeeSheet(Base):
    __tablename__ = 'finance_feesheet'
    __table_args__ = (
        CheckConstraint('"rate" >= 0'),
        Index('finance_feesheet_branch_term_id_85e0f9a4_uniq', 'branch', 'term_id', unique=True),
        Index('finance_feesheet_term_id_b585b874', 'term_id'),
        Index('finance_feesheet_updated_by_id_d31e6464', 'updated_by_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    branch: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شعبه', 'pos': 1})
    rate: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, info={'label': 'هزینه\u200cی حق\u200cالتدریس هر ساعت (تومان)', 'pos': 3})
    overrides: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict, info={'label': 'ساعت\u200cهای دستی', 'pos': 4})
    notes: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict, info={'label': 'توضیحات مدرسین', 'pos': 5})
    extras: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'اضافه حق\u200cالتدریس (مبلغ، دپارتمان، مدرسین، دلیل)', 'pos': 8})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'updated at', 'pos': 6, 'auto': True})
    term_id: Mapped[int] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='CASCADE'), nullable=False, info={'label': 'دوره', 'pos': 2})
    updated_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey('auth_user.id', ondelete='SET NULL'), info={'label': 'updated by', 'pos': 7})



class AuditLog(Base):
    __tablename__ = 'logs_auditlog'
    __table_args__ = (
        Index('logs_auditlog_action_2dbb7adc', 'action'),
        Index('logs_auditlog_actor_id_3e08574a', 'actor_id'),
        Index('logs_auditlog_branch_91b6afda', 'branch'),
        Index('logs_auditlog_category_b3b2a7a3', 'category'),
        Index('logs_auditlog_created_at_06883a43', 'created_at'),
        Index('logs_auditlog_identifier_24ea3323', 'identifier'),
        Index('logs_auditlog_status_209232fc', 'status'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'زمان', 'pos': 1, 'auto': True})
    category: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'دسته', 'pos': 2})
    action: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'کد رویداد', 'pos': 3})
    summary: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'شرح', 'pos': 4})
    status: Mapped[str] = mapped_column(String(8), nullable=False, default='success', info={'label': 'وضعیت', 'pos': 5})
    actor_name: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'انجام\u200cدهنده', 'pos': 7})
    actor_role: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'سمت', 'pos': 8})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 9})
    target_type: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'نوع مورد', 'pos': 10})
    target_id: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'شناسه\u200cی مورد', 'pos': 11})
    target_label: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'مورد', 'pos': 12})
    changes: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'تغییرات', 'pos': 13})
    identifier: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شناسه\u200cی واردشده', 'pos': 14})
    user_agent: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'مرورگر', 'pos': 16})
    ip: Mapped[Optional[str]] = mapped_column(String(39), info={'label': 'آدرس IP', 'pos': 15})
    actor_id: Mapped[Optional[int]] = mapped_column(ForeignKey('auth_user.id', ondelete='SET NULL'), info={'label': 'actor', 'pos': 6})



class Member(Base):
    __tablename__ = 'members_member'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    national_id: Mapped[str] = mapped_column(String(10), nullable=False, default='', unique=True, info={'label': 'کد ملی', 'pos': 2})
    province: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'استان', 'pos': 5})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 6})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ عضویت', 'pos': 10, 'auto': True})
    user_id: Mapped[int] = mapped_column(ForeignKey('auth_user.id', ondelete='CASCADE'), nullable=False, unique=True, info={'label': 'حساب کاربری', 'pos': 1})
    birth_date: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'تاریخ تولد', 'pos': 9})
    father_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام پدر', 'pos': 7})
    gender: Mapped[str] = mapped_column(String(5), nullable=False, default='', info={'label': 'جنسیت', 'pos': 8})
    membership_code: Mapped[Optional[str]] = mapped_column(String(20), unique=True, info={'label': 'کد عضویت', 'pos': 3})
    phone: Mapped[Optional[str]] = mapped_column(String(15), unique=True, info={'label': 'شماره موبایل', 'pos': 4})
    card_expires_at: Mapped[Optional[datetime.date]] = mapped_column(Date, info={'label': 'تاریخ انقضای کارت عضویت', 'pos': 11})



class Class(Base):
    __tablename__ = 'class_management_class'
    __table_args__ = (
        CheckConstraint('"capacity" >= 0'),
        CheckConstraint('"makeup_sessions" >= 0'),
        CheckConstraint('"max_age" >= 0'),
        CheckConstraint('"min_age" >= 0'),
        Index('class_management_class_department_id_6e59b2d1', 'department_id'),
        Index('class_management_class_lesson_id_735120c9', 'lesson_id'),
        Index('class_management_class_teacher_id_8451d358', 'teacher_id'),
        Index('class_management_class_term_id_09a60a8e', 'term_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام کلاس', 'pos': 1})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 9})
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, info={'label': 'ظرفیت', 'pos': 12})
    start_date: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'تاریخ شروع', 'pos': 14})
    day: Mapped[str] = mapped_column(String(50), nullable=False, default='', info={'label': 'روز هفته', 'pos': 15})
    start_time: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'ساعت شروع', 'pos': 16})
    entry_time: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'ساعت پایان/ورود', 'pos': 17})
    gender: Mapped[str] = mapped_column(String(10), nullable=False, default='مختلط', info={'label': 'جنسیت', 'pos': 18})
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'منتشرشده در سایت', 'pos': 20})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 24, 'auto': True})
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now, info={'label': 'updated at', 'pos': 25, 'auto': True})
    department_id: Mapped[int] = mapped_column(ForeignKey('class_management_department.id', ondelete='RESTRICT'), nullable=False, info={'label': 'department', 'pos': 8})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='حضوری', info={'label': 'نوع برگزاری', 'pos': 3})
    is_national: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'سراسری (بدون وابستگی به شعبه)', 'pos': 4})
    has_online_exam: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'آزمون آنلاین دارد', 'pos': 13})
    age_limit_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'رده سنی دارد', 'pos': 21})
    prerequisite_mode: Mapped[str] = mapped_column(String(3), nullable=False, default='all', info={'label': 'حالت پیش\u200cنیازها', 'pos': 19})
    is_special: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'در دوره\u200cهای ویژه', 'pos': 7})
    cancelled_sessions: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'جلسه\u200cهای کنسل\u200cشده', 'pos': 5})
    makeup_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد جلسه\u200cهای جبرانی', 'pos': 6})
    teacher_id: Mapped[Optional[int]] = mapped_column(ForeignKey('core_employee.id', ondelete='SET NULL'), info={'label': 'teacher', 'pos': 10})
    term_id: Mapped[Optional[int]] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='SET NULL'), info={'label': 'term', 'pos': 11})
    lesson_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='SET NULL'), info={'label': 'درس', 'pos': 2})
    max_age: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'حداکثر سن', 'pos': 23})
    min_age: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'حداقل سن', 'pos': 22})



class Notification(Base):
    __tablename__ = 'class_management_notification'
    __table_args__ = (
        Index('class_manag_member__2a66ef_idx', 'member_id', 'is_read'),
        Index('class_management_notification_batch_id_8a08463c', 'batch_id'),
        Index('class_management_notification_member_id_19135bd2', 'member_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default='manual', info={'label': 'نوع', 'pos': 3})
    title: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'عنوان', 'pos': 4})
    text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن', 'pos': 5})
    class_name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام کلاس (در صورت اعلان کلاسی)', 'pos': 6})
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'خوانده\u200cشده', 'pos': 7})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 8, 'auto': True})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'دانش\u200cپژوه', 'pos': 1})
    batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_notificationbatch.id', ondelete='SET NULL'), info={'label': 'batch', 'pos': 2})



class Question(Base):
    __tablename__ = 'class_management_question'
    __table_args__ = (
        Index('class_management_question_lesson_id_0012782a', 'lesson_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن سؤال', 'pos': 2})
    options: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'گزینه\u200cها', 'pos': 3})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 4, 'auto': True})
    lesson_id: Mapped[int] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='CASCADE'), nullable=False, info={'label': 'درس', 'pos': 1})
    # سؤال غیرفعال در بانک می‌ماند ولی در آزمون‌ها نمی‌آید
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true(), info={'label': 'فعال', 'pos': 5})



class QuestionSubmission(Base):
    __tablename__ = 'class_management_questionsubmission'
    __table_args__ = (
        CheckConstraint('"approved_count" >= 0'),
        Index('class_management_questionsubmission_lesson_id_1aa36c92', 'lesson_id'),
        Index('class_management_questionsubmission_teacher_id_ea44292f', 'teacher_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    questions: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'سؤال\u200cها', 'pos': 3})
    status: Mapped[str] = mapped_column(String(10), nullable=False, default='pending', info={'label': 'وضعیت', 'pos': 4})
    approved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد سؤال واردشده به بانک', 'pos': 5})
    note: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'توضیح/دلیل رد', 'pos': 6})
    reviewed_by: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'بررسی\u200cکننده', 'pos': 7})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ارسال', 'pos': 9, 'auto': True})
    lesson_id: Mapped[int] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='CASCADE'), nullable=False, info={'label': 'درس', 'pos': 2})
    teacher_id: Mapped[int] = mapped_column(ForeignKey('core_employee.id', ondelete='CASCADE'), nullable=False, info={'label': 'مدرس', 'pos': 1})
    reviewed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'تاریخ بررسی', 'pos': 8})



class Seminar(Base):
    __tablename__ = 'class_management_seminar'
    __table_args__ = (
        CheckConstraint('"capacity" >= 0'),
        Index('class_management_seminar_department_id_98aa6615', 'department_id'),
        Index('class_management_seminar_lesson_id_234215cb', 'lesson_id'),
        Index('class_management_seminar_teacher_id_c7b11494', 'teacher_id'),
        Index('class_management_seminar_term_id_1c0328e0', 'term_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام سمینار/کارگاه', 'pos': 1})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='حضوری', info={'label': 'نوع برگزاری', 'pos': 4})
    is_national: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'سراسری (بدون وابستگی به استان)', 'pos': 5})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 7})
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, info={'label': 'ظرفیت', 'pos': 10})
    description: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'توضیحات', 'pos': 11})
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'منتشرشده', 'pos': 12})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ثبت', 'pos': 13, 'auto': True})
    department_id: Mapped[int] = mapped_column(ForeignKey('class_management_department.id', ondelete='RESTRICT'), nullable=False, info={'label': 'department', 'pos': 2})
    is_special: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'در دوره\u200cهای ویژه', 'pos': 6})
    teacher_id: Mapped[Optional[int]] = mapped_column(ForeignKey('core_employee.id', ondelete='SET NULL'), info={'label': 'teacher', 'pos': 9})
    term_id: Mapped[Optional[int]] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='SET NULL'), info={'label': 'دوره', 'pos': 8})
    lesson_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='SET NULL'), info={'label': 'درس', 'pos': 3})



class TeacherLessonPermission(Base):
    __tablename__ = 'class_management_teacherlessonpermission'
    __table_args__ = (
        Index('class_management_teacherlessonpermission_lesson_id_b27463d4', 'lesson_id'),
        Index('class_management_teacherlessonpermission_teacher_id_0860e3b7', 'teacher_id'),
        Index('class_management_teacherlessonpermission_teacher_i_afb4d613', 'teacher_id', 'lesson_id', unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ صدور مجوز', 'pos': 3, 'auto': True})
    lesson_id: Mapped[int] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='CASCADE'), nullable=False, info={'label': 'درس', 'pos': 2})
    teacher_id: Mapped[int] = mapped_column(ForeignKey('core_employee.id', ondelete='CASCADE'), nullable=False, info={'label': 'مدرس', 'pos': 1})



class Feedback(Base):
    __tablename__ = 'feedback_feedback'
    __table_args__ = (
        Index('feedback_feedback_member_id_9f0bcf23', 'member_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    kind: Mapped[str] = mapped_column(String(12), nullable=False, default='', info={'label': 'نوع', 'pos': 2})
    phone: Mapped[str] = mapped_column(String(15), nullable=False, default='', info={'label': 'شماره تماس', 'pos': 3})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 4})
    message: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن پیام', 'pos': 5})
    status: Mapped[str] = mapped_column(String(10), nullable=False, default='pending', info={'label': 'وضعیت', 'pos': 6})
    replier_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام پاسخ\u200cدهنده', 'pos': 7})
    reply_text: Mapped[str] = mapped_column(Text, nullable=False, default='', info={'label': 'متن پاسخ', 'pos': 8})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ثبت', 'pos': 10, 'auto': True})
    replied_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'تاریخ پاسخ', 'pos': 9})
    member_id: Mapped[Optional[int]] = mapped_column(ForeignKey('members_member.id', ondelete='SET NULL'), info={'label': 'فرستنده', 'pos': 1})



class GeneralSurveyResponse(Base):
    __tablename__ = 'feedback_generalsurveyresponse'
    __table_args__ = (
        UniqueConstraint('survey_id', 'member_id', name='uniq_general_survey_member'),
        Index('feedback_generalsurveyresponse_member_id_7eea8af2', 'member_id'),
        Index('feedback_generalsurveyresponse_survey_id_b876fdfa', 'survey_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 3})
    answers: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'پاسخ\u200cها', 'pos': 4})
    submitted_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'زمان شرکت', 'pos': 5, 'auto': True})
    survey_id: Mapped[int] = mapped_column(ForeignKey('feedback_generalsurvey.id', ondelete='CASCADE'), nullable=False, info={'label': 'survey', 'pos': 1})
    member_id: Mapped[Optional[int]] = mapped_column(ForeignKey('members_member.id', ondelete='SET NULL'), info={'label': 'دانش\u200cپژوه', 'pos': 2})



class EmployeeOTPCode(Base):
    __tablename__ = 'members_employeeotpcode'
    __table_args__ = (
        Index('members_employeeotpcode_employee_id_12fa4d9f', 'employee_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    code: Mapped[str] = mapped_column(String(6), nullable=False, default='', info={'label': 'کد', 'pos': 2})
    purpose: Mapped[str] = mapped_column(String(10), nullable=False, default='reset', info={'label': 'هدف', 'pos': 3})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'زمان ساخت', 'pos': 4, 'auto': True})
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, info={'label': 'زمان انقضا', 'pos': 5})
    is_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'استفاده\u200cشده', 'pos': 6})
    employee_id: Mapped[int] = mapped_column(ForeignKey('core_employee.id', ondelete='CASCADE'), nullable=False, info={'label': 'مدرس', 'pos': 1})



class MemberBan(Base):
    __tablename__ = 'members_memberban'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    reason: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'دلیل محرومیت', 'pos': 2})
    banned_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ محرومیت', 'pos': 3, 'auto': True})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, unique=True, info={'label': 'member', 'pos': 1})
    banned_by: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'محروم\u200cشده توسط', 'pos': 4})
    ends_at: Mapped[Optional[datetime.date]] = mapped_column(Date, info={'label': 'تاریخ پایان محرومیت', 'pos': 5})



class OTPCode(Base):
    __tablename__ = 'members_otpcode'
    __table_args__ = (
        Index('members_otpcode_member_id_ee84d074', 'member_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    code: Mapped[str] = mapped_column(String(6), nullable=False, default='', info={'label': 'کد', 'pos': 2})
    purpose: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'هدف', 'pos': 3})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'زمان ساخت', 'pos': 4, 'auto': True})
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, info={'label': 'زمان انقضا', 'pos': 5})
    is_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'استفاده\u200cشده', 'pos': 6})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'دانش\u200cپژوه', 'pos': 1})



class class_management_class_prerequisites(Base):
    __tablename__ = 'class_management_class_prerequisites'
    __table_args__ = (
        Index('class_management_class_prerequisites_class_id_1ef57294', 'class_id'),
        Index('class_management_class_prerequisites_class_id_less_f271fdb5', 'class_id', 'lesson_id', unique=True),
        Index('class_management_class_prerequisites_lesson_id_493aa8e6', 'lesson_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    class_id: Mapped[int] = mapped_column(ForeignKey('class_management_class.id', ondelete='CASCADE'), nullable=False, info={'label': 'class', 'pos': 1})
    lesson_id: Mapped[int] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='CASCADE'), nullable=False, info={'label': 'lesson', 'pos': 2})



class Enrollment(Base):
    __tablename__ = 'class_management_enrollment'
    __table_args__ = (
        CheckConstraint('"exam_score" >= 0'),
        CheckConstraint('"practical_score" >= 0'),
        CheckConstraint('"score" >= 0'),
        CheckConstraint('"term_order" >= 0'),
        CheckConstraint('"term_year" >= 0'),
        Index('class_management_enrollment_class_obj_id_7f1475f7', 'class_obj_id'),
        Index('class_management_enrollment_class_obj_id_member_id_b6d0d5bf', 'class_obj_id', 'member_id', unique=True),
        Index('class_management_enrollment_lesson_id_cf8443ec', 'lesson_id'),
        Index('class_management_enrollment_member_id_30f7130c', 'member_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    enrolled_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ثبت\u200cنام', 'pos': 4, 'auto': True})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'member', 'pos': 3})
    absent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'غایب در کلاس', 'pos': 16})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه (نسخه\u200cی ثابت)', 'pos': 11})
    class_name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام کلاس (نسخه\u200cی ثابت)', 'pos': 8})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'نوع برگزاری (نسخه\u200cی ثابت)', 'pos': 12})
    department_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام دپارتمان (نسخه\u200cی ثابت)', 'pos': 10})
    lesson_name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام درس (نسخه\u200cی ثابت)', 'pos': 9})
    class_obj_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_class.id', ondelete='SET NULL'), info={'label': 'class obj', 'pos': 1})
    lesson_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='SET NULL'), info={'label': 'lesson', 'pos': 2})
    score: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'نمره', 'pos': 5})
    duration_hours: Mapped[Optional[float]] = mapped_column(Float, info={'label': 'مدت دوره به ساعت (نسخه\u200cی ثابت)', 'pos': 15})
    term_order: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'شماره\u200cی دوره (نسخه\u200cی ثابت)', 'pos': 14})
    term_year: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'سال دوره (نسخه\u200cی ثابت)', 'pos': 13})
    exam_score: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'نمره\u200cی آزمون آنلاین (از ۵۰)', 'pos': 7})
    practical_score: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'نمره\u200cی عملی (از ۵۰)', 'pos': 6})



class SeminarEnrollment(Base):
    __tablename__ = 'class_management_seminarenrollment'
    __table_args__ = (
        UniqueConstraint('seminar_id', 'member_id', name='unique_seminar_member'),
        Index('class_management_seminarenrollment_member_id_6432ef8a', 'member_id'),
        Index('class_management_seminarenrollment_seminar_id_e4e90490', 'seminar_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    enrolled_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ ثبت\u200cنام', 'pos': 3, 'auto': True})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'member', 'pos': 2})
    seminar_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_seminar.id', ondelete='SET NULL'), info={'label': 'seminar', 'pos': 1})



class SeminarSession(Base):
    __tablename__ = 'class_management_seminarsession'
    __table_args__ = (
        Index('class_management_seminarsession_seminar_id_f19e624b', 'seminar_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    date: Mapped[str] = mapped_column(String(20), nullable=False, default='', info={'label': 'تاریخ', 'pos': 2})
    start_time: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'ساعت شروع', 'pos': 3})
    end_time: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'ساعت پایان', 'pos': 4})
    seminar_id: Mapped[int] = mapped_column(ForeignKey('class_management_seminar.id', ondelete='CASCADE'), nullable=False, info={'label': 'seminar', 'pos': 1})



class ClassSurveyQuestion(Base):
    __tablename__ = 'feedback_classsurveyquestion'
    __table_args__ = (
        CheckConstraint('"order" >= 0'),
        Index('feedback_classsurveyquestion_class_obj_id_e3572f21', 'class_obj_id'),
        Index('feedback_classsurveyquestion_survey_id_2d61af12', 'survey_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    text: Mapped[str] = mapped_column(String(500), nullable=False, default='', info={'label': 'متن سؤال', 'pos': 3})
    kind: Mapped[str] = mapped_column(String(6), nullable=False, default='choice', info={'label': 'نوع', 'pos': 4})
    options: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'گزینه\u200cها', 'pos': 5})
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'ترتیب', 'pos': 6})
    class_obj_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_class.id', ondelete='CASCADE'), info={'label': 'کلاس (فقط برای سؤال اختصاصی)', 'pos': 2})
    survey_id: Mapped[Optional[int]] = mapped_column(ForeignKey('feedback_classsurvey.id', ondelete='CASCADE'), info={'label': 'survey', 'pos': 1})



class AttendanceMark(Base):
    __tablename__ = 'class_management_attendancemark'
    __table_args__ = (
        CheckConstraint('"session" >= 0'),
        UniqueConstraint('enrollment_id', 'session', name='unique_attendance_per_session'),
        Index('class_management_attendancemark_enrollment_id_9a282389', 'enrollment_id'),
        Index('class_management_attendancemark_marked_by_id_171021ba', 'marked_by_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    session: Mapped[int] = mapped_column(Integer, nullable=False, info={'label': 'شماره\u200cی جلسه', 'pos': 2})
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'created at', 'pos': 4, 'auto': True})
    enrollment_id: Mapped[int] = mapped_column(ForeignKey('class_management_enrollment.id', ondelete='CASCADE'), nullable=False, info={'label': 'enrollment', 'pos': 1})
    marked_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey('auth_user.id', ondelete='SET NULL'), info={'label': 'marked by', 'pos': 3})



class PlacementAttempt(Base):
    __tablename__ = 'class_management_placementattempt'
    __table_args__ = (
        CheckConstraint('"correct_count" >= 0'),
        CheckConstraint('"score" >= 0'),
        CheckConstraint('"total_count" >= 0'),
        CheckConstraint('"violations" >= 0'),
        Index('class_management_placementattempt_enrollment_id_e81a1a4d', 'enrollment_id'),
        Index('class_management_placementattempt_lesson_id_57eaf022', 'lesson_id'),
        Index('class_management_placementattempt_member_id_1d5bebd9', 'member_id'),
        Index('unique_class_exam_per_enrollment', 'enrollment_id', postgresql_where=text("kind = 'class'"), unique=True),
        Index('unique_free_exam_per_member_lesson', 'member_id', 'lesson_id', postgresql_where=text("kind = 'free'"), unique=True),
        Index('unique_placement_per_member_lesson', 'member_id', 'lesson_id', postgresql_where=text("kind = 'placement'"), unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    status: Mapped[str] = mapped_column(String(12), nullable=False, default='in_progress', info={'label': 'وضعیت', 'pos': 9})
    layout: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'چیدمان سؤال\u200cها', 'pos': 10})
    answers: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict, info={'label': 'پاسخ\u200cها', 'pos': 11})
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد سؤال', 'pos': 13})
    violations: Mapped[int] = mapped_column(Integer, nullable=False, default=0, info={'label': 'تعداد تخلف ثبت\u200cشده', 'pos': 15})
    auto_submitted: Mapped[str] = mapped_column(String(40), nullable=False, default='', info={'label': 'دلیل ارسال خودکار', 'pos': 16})
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'شروع', 'pos': 17, 'auto': True})
    deadline: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, info={'label': 'مهلت پایان', 'pos': 18})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'member', 'pos': 3})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 7})
    class_type: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'نوع برگزاری', 'pos': 8})
    department_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'نام دپارتمان', 'pos': 6})
    lesson_name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام درس', 'pos': 5})
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default='placement', info={'label': 'نوع آزمون', 'pos': 1})
    correct_count: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'تعداد پاسخ درست', 'pos': 12})
    score: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'نمره (۰ تا ۱۰۰)', 'pos': 14})
    finished_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime, info={'label': 'پایان', 'pos': 19})
    lesson_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_lesson.id', ondelete='SET NULL'), info={'label': 'درس', 'pos': 4})
    enrollment_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_enrollment.id', ondelete='SET NULL'), info={'label': 'ثبت\u200cنام (برای آزمون کلاسی)', 'pos': 2})



class ClassSurveyResponse(Base):
    __tablename__ = 'feedback_classsurveyresponse'
    __table_args__ = (
        Index('feedback_classsurveyresponse_member_id_015db8d2', 'member_id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    class_name: Mapped[str] = mapped_column(String(200), nullable=False, default='', info={'label': 'نام کلاس', 'pos': 4})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 5})
    answers: Mapped[Any] = mapped_column(JSON, nullable=False, default=list, info={'label': 'پاسخ\u200cها', 'pos': 6})
    submitted_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'زمان شرکت', 'pos': 7, 'auto': True})
    enrollment_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_enrollment.id', ondelete='SET NULL'), unique=True, info={'label': 'ثبت\u200cنام', 'pos': 2})
    member_id: Mapped[Optional[int]] = mapped_column(ForeignKey('members_member.id', ondelete='SET NULL'), info={'label': 'دانش\u200cپژوه', 'pos': 1})
    seminar_enrollment_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_seminarenrollment.id', ondelete='SET NULL'), unique=True, info={'label': 'ثبت\u200cنام سمینار', 'pos': 3})


class SectionAccess(Base):
    """دسترسی به بخش‌ها برای هر (دوره، شعبه). نبودن رکورد = پیش‌فرض: همه فعال، جز مشاهده‌ی کلاس‌های ترم قبل."""
    __tablename__ = 'academic_calendar_sectionaccess'
    __table_args__ = (
        Index('academic_calendar_sectionaccess_term_id_branch_uniq', 'term_id', 'branch', unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    term_id: Mapped[int] = mapped_column(ForeignKey('academic_calendar_academicterm.id', ondelete='CASCADE'), nullable=False, info={'label': 'دوره', 'pos': 1})
    branch: Mapped[str] = mapped_column(String(150), nullable=False, default='', info={'label': 'شعبه', 'pos': 2})
    finance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'امور مالی', 'pos': 3})
    attendance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'حضور و غیاب', 'pos': 4})
    certificate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'گواهینامه', 'pos': 5})
    exam: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'آزمون', 'pos': 6})
    survey: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'نظرسنجی', 'pos': 7})
    prev_classes: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, info={'label': 'مشاهده‌ی کلاس‌های ترم قبل', 'pos': 8})
    general_survey: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'نظرسنجی‌های عمومی', 'pos': 9})
    placement_exam: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'آزمون تعیین سطح', 'pos': 10})
    free_exam: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, info={'label': 'آزمون آزاد', 'pos': 11})


class Certificate(Base):
    """گواهینامه‌ی صادرشده + کد صحت‌سنجی (QR). مشخصات همان لحظه‌ی صدور ذخیره می‌شود تا با برگه‌ی چاپی یکی باشد."""
    __tablename__ = 'class_management_certificate'
    __table_args__ = (
        UniqueConstraint('enrollment_id', name='uq_certificate_enrollment'),
        UniqueConstraint('attempt_id', name='uq_certificate_attempt'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, info={'label': 'ID', 'pos': 0})
    code: Mapped[str] = mapped_column(String(14), nullable=False, unique=True, index=True, info={'label': 'کد صحت‌سنجی', 'pos': 1})
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default='class', info={'label': 'نوع', 'pos': 2})
    enrollment_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_enrollment.id', ondelete='CASCADE'), info={'label': 'ثبت‌نام', 'pos': 3})
    attempt_id: Mapped[Optional[int]] = mapped_column(ForeignKey('class_management_placementattempt.id', ondelete='CASCADE'), info={'label': 'آزمون آزاد', 'pos': 4})
    member_id: Mapped[int] = mapped_column(ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False, info={'label': 'دانش‌پژوه', 'pos': 5})
    full_name: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'نام', 'pos': 6})
    national_id: Mapped[str] = mapped_column(String(10), nullable=False, default='', info={'label': 'کد ملی', 'pos': 7})
    course: Mapped[str] = mapped_column(String(300), nullable=False, default='', info={'label': 'عنوان دوره', 'pos': 8})
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default='', info={'label': 'شعبه', 'pos': 9})
    class_type: Mapped[str] = mapped_column(String(50), nullable=False, default='', info={'label': 'نوع دوره', 'pos': 10})
    hours: Mapped[Optional[int]] = mapped_column(Integer, info={'label': 'ساعت', 'pos': 11})
    start_date: Mapped[Optional[str]] = mapped_column(String(20), info={'label': 'شروع', 'pos': 12})
    end_date: Mapped[Optional[str]] = mapped_column(String(20), info={'label': 'پایان', 'pos': 13})
    issued_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=_now, info={'label': 'تاریخ صدور', 'pos': 14, 'auto': True})
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('false'), info={'label': 'ابطال‌شده', 'pos': 15})
