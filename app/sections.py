# -*- coding: utf-8 -*-
"""
«دسترسی‌های خاص» مسئول آموزش: باز/بسته‌کردن هر کارت، بخش و عملیات.

  - «مدیر کل» همیشه به همه‌چیز دسترسی دارد.
  - برای هر «مسئول آموزش» فهرست دسترسی‌های بسته در Employee.denied_sections ذخیره می‌شود (پیش‌فرض: همه باز).
  - دسترسی‌ها درختی‌اند: بستن یک شاخه همه‌ی زیرشاخه‌هایش را هم می‌بندد.
  - قفل دو لایه است: میدلور main.py (بر اساس آدرس API) + بررسی داخل خود مسیرها برای فیلدها (require_perm / can).
  - بخش‌هایی که همیشه فقط برای مدیر کل‌اند (تنظیمات دوره، شعب، متصدیان، گزارشات، لاگ، اسلایدشو، قوانین،
    ویرایش تقویم، قالب مشترک نظرسنجی) اینجا نیستند.

هنگام افزودن دسترسی تازه: اینجا به TREE اضافه کنید، قفل سرور را بگذارید و در sada-admin-officer.html
(جدول OP_HIDE) عنصر مربوط را معرفی کنید.
"""
import re

from .auth import Principal
from .common import forbidden
from .permissions import ROLE_OFFICER, staff_role


def _n(key, label, *children, grant=False):
    """grant=True: دسترسی «پیش‌فرض بسته» (مدیر کل باید صریحاً بدهد)؛ بقیه پیش‌فرض باز."""
    return {'key': key, 'label': label, 'children': list(children), 'grant': grant}


TREE = [
    _n('edu', 'آموزش',
       _n('edu.courses', 'مدیریت دوره و دپارتمان‌ها',
          _n('edu.departments', 'دپارتمان‌ها (مشاهده)',
             _n('edu.departments.toggle', 'فعال/غیرفعال‌کردن دپارتمان در شعبه')),
          _n('edu.lessons', 'درس‌ها (مشاهده)',
             _n('edu.lessons.add', 'افزودن درس'),
             _n('edu.lessons.edit', 'ویرایش درس'),
             _n('edu.lessons.delete', 'حذف درس'),
             _n('edu.lessons.nocert', 'تعیین «عدم ارائه‌ی گواهینامه»')),
          _n('edu.classes', 'کلاس‌ها (مشاهده‌ی لیست)',
             _n('edu.classes.create', 'درج کلاس'),
             _n('edu.classes.edit', 'ویرایش کلاس',
                _n('edu.classes.edit.teacher', 'تغییر مدرس کلاس'),
                _n('edu.classes.edit.capacity', 'تغییر ظرفیت'),
                _n('edu.classes.edit.schedule', 'تغییر روز و ساعت'),
                _n('edu.classes.edit.gender', 'تغییر جنسیت کلاس')),
             _n('edu.classes.delete', 'حذف کلاس (فقط کلاس بدون دانش‌پژوه)'),
             _n('edu.classes.publish', 'فعال/غیرفعال‌کردن کلاس'),
             _n('edu.classes.prereq', 'تعیین پیش‌نیاز'),
             _n('edu.classes.age', 'تعیین رده‌ی سنی'),
             _n('edu.classes.exam', 'فعال/غیرفعال‌کردن آزمون آنلاین'),
             _n('edu.classes.special', 'قرار دادن در دوره‌های ویژه'),
             _n('edu.classes.virtual', 'ثبت کلاس مجازی'),
             _n('edu.classes.national', 'برگزاری ملی (همه‌ی استان‌ها)'),
             _n('edu.classes.seminar', 'درج سمینار و کارگاه'),
             _n('edu.classes.seminar_delete', 'حذف سمینار و کارگاه (فقط بدون دانش‌پژوه)'),
             _n('edu.classes.students', 'دانش‌پژوهان کلاس (مشاهده)',
                _n('edu.classes.students.add', 'درج دانش‌پژوه در کلاس'),
                _n('edu.classes.students.remove', 'حذف دانش‌پژوه از کلاس')),
             _n('edu.classes.print', 'پرینت لیست کلاس'),
             _n('edu.classes.excel', 'خروجی اکسل لیست کلاس'))),
       _n('edu.exam', 'آزمون',
          _n('edu.scores', 'درج نمرات (مشاهده)',
             _n('edu.scores.save', 'ثبت نمره و حضور/غیبت')),
          _n('edu.qbank', 'بانک سوالات',
             _n('edu.qbank.add', 'افزودن سؤال'),
             _n('edu.qbank.edit', 'ویرایش سؤال'),
             _n('edu.qbank.delete', 'حذف سؤال'),
             _n('edu.qbank.import', 'ایمپورت از اکسل'),
             _n('edu.qbank.export_lesson', 'خروجی اکسل سؤالات یک درس'),
             _n('edu.qbank.export_all', 'خروجی اکسل کل بانک سوالات'),
             _n('edu.qbank.requests', 'سؤالات درخواست‌شده‌ی مدرسین',
                _n('edu.qbank.requests.approve', 'تأیید سؤالات'),
                _n('edu.qbank.requests.reject', 'رد سؤالات')))),
       _n('edu.records', 'سوابق آموزشی',
          _n('edu.records.certificate', 'دریافت مدرک'),
          _n('edu.records.reset', 'اجازه‌ی آزمون مجدد')),
       _n('edu.calendar', 'تقویم آموزشی (مشاهده)'),
       _n('edu.attendance', 'حضور و غیاب آنلاین',
          _n('edu.attendance.save', 'ثبت و ویرایش حضور و غیاب'),
          _n('edu.attendance.excel', 'خروجی اکسل حضور و غیاب'))),
    _n('hr', 'نیروی انسانی',
       _n('hr.teachers', 'مدرسین تأییدشده',
          _n('hr.teachers.info', 'مشاهده‌ی اطلاعات کامل مدرس'),
          _n('hr.teachers.edit', 'ویرایش اطلاعات مدرس',
             _n('hr.teachers.edit.login', 'تغییر نام کاربری و رمز عبور'),
             _n('hr.teachers.edit.iban', 'تغییر شماره شبا')),
          _n('hr.teachers.delete', 'حذف مدرس'),
          _n('hr.teachers.perm', 'مجوزهای درج سؤال مدرس')),
       _n('hr.applicants', 'مدرسین متقاضی',
          _n('hr.applicants.add', 'افزودن دستی مدرس'),
          _n('hr.applicants.approve', 'تأیید درخواست و ساخت حساب'),
          _n('hr.applicants.reject', 'رد/حذف درخواست')),
       _n('hr.members', 'اعضا (جستجو و مشاهده)',
          _n('hr.members.edit', 'ویرایش اطلاعات عضو',
             _n('hr.members.edit.identity', 'تغییر کد ملی و کد عضویت')))),
    _n('bans', 'محرومیت دانش‌پژوهان',
       _n('bans.add', 'محروم‌کردن'),
       _n('bans.remove', 'برداشتن محرومیت')),
    _n('fb', 'انتقادات و پیشنهادات',
       _n('fb.review', 'بررسی و پاسخ',
          _n('fb.review.complaints', 'انتقادات (مشاهده)',
             _n('fb.review.complaints.reply', 'پاسخ به انتقاد')),
          _n('fb.review.suggestions', 'پیشنهادات (مشاهده)',
             _n('fb.review.suggestions.reply', 'پاسخ به پیشنهاد'))),
       _n('fb.template', 'ویرایش قالب مشترک نظرسنجی کلاسی (برای همه‌ی شعبه‌ها)', grant=True),
       _n('fb.general', 'نظرسنجی کلی', 
          _n('fb.general.edit', 'ساخت، ویرایش و حذف نظرسنجی کلی (برای همه‌ی شعبه‌ها)'),
          _n('fb.general.results', 'مشاهده‌ی نتایج (فقط شعبه‌ی خودش)'), grant=True),
       _n('fb.survey', 'نظرسنجی کلاسی',
          _n('fb.survey.customize', 'شخصی‌سازی و بازگشت به قالب کلی'),
          _n('fb.survey.add', 'افزودن سؤال به نظرسنجی کلاس'),
          _n('fb.survey.edit', 'ویرایش و ترتیب سؤال‌ها'),
          _n('fb.survey.delete', 'حذف سؤال'))),
    _n('support', 'پشتیبانی',
       _n('support.reply', 'پاسخ به درخواست')),
    _n('notices', 'اعلانات دانش‌پژوهان',
       _n('notices.all', 'ارسال به همه‌ی دانش‌پژوهان شعبه'),
       _n('notices.class', 'ارسال به یک کلاس (در اعلانات و لیست کلاس‌ها)'),
       _n('notices.member', 'ارسال به یک دانش‌پژوه'),
       _n('notices.history', 'مشاهده‌ی اعلان‌های ارسال‌شده')),
    _n('announce', 'اطلاعیه‌ها',
       _n('announce.add', 'افزودن اطلاعیه'),
       _n('announce.edit', 'ویرایش اطلاعیه'),
       _n('announce.delete', 'حذف اطلاعیه')),
    _n('finance', 'امور مالی',
       _n('finance.calc', 'محاسبه‌ی حق‌التدریس',
          _n('finance.calc.rate', 'تعیین هزینه‌ی هر ساعت'),
          _n('finance.calc.hours', 'تغییر دستی ساعت تدریس'),
          _n('finance.calc.notes', 'ثبت توضیحات'),
          _n('finance.calc.extra', 'اضافه حق‌التدریس')),
       _n('finance.print', 'چاپ / ذخیره‌ی PDF'),
       _n('finance.excel', 'خروجی اکسل')),
    _n('reports', 'گزارشات و آمار',
       _n('reports.analytics', 'آمار و تحلیل (فقط شعبه‌ی خودش)'),
       _n('reports.general', 'گزارش کلی (فقط شعبه‌ی خودش)'), grant=True),
    _n('slideshow', 'اسلایدشو صفحه‌ی اصلی سایت',
       _n('slideshow.slides', 'اسلایدها (افزودن، ویرایش، حذف، ترتیب)'),
       _n('slideshow.settings', 'تنظیمات نمایش اسلایدشو'), grant=True),
    _n('rules', 'ویرایش قوانین و مقررات سایت', grant=True),
    _n('logs', 'لاگ (فقط رویدادهای شعبه‌ی خودش)',
       _n('logs.export', 'خروجی اکسل (CSV) لاگ'), grant=True),
    _n('account', 'حساب کاربری خود',
       _n('account.edit', 'ویرایش مشخصات، نام کاربری و رمز عبور')),
]

GRANT_KEYS = set()  # کلیدهای «پیش‌فرض بسته»
ALL_KEYS = []       # به ترتیب درخت
LABELS = {}         # کلید ← برچسب
PATHS = {}          # کلید ← مسیر خوانا («آموزش ← ... ← درج کلاس»)
CHAIN = {}          # کلید ← خودش و همه‌ی شاخه‌های بالادست


def _index(nodes, chain, labels):
    for node in nodes:
        key = node['key']
        ALL_KEYS.append(key)
        if node['grant']:
            GRANT_KEYS.add(key)
        LABELS[key] = node['label']
        CHAIN[key] = chain + [key]
        PATHS[key] = ' ← '.join(labels + [node['label']])
        _index(node['children'], chain + [key], labels + [node['label']])


_index(TREE, [], [])

# کلیدهای نسخه‌ی قبلی (هفت بخش کلی) ← کلیدهای تازه؛ تنظیمات قبلی مدیر کل از بین نمی‌رود
LEGACY = {
    'classes': ['edu.classes', 'edu.lessons', 'edu.scores', 'edu.records'],
    'questions': ['edu.qbank'],
    'teachers': ['hr.teachers', 'hr.applicants'],
    'members': ['hr.members', 'bans'],
    'feedback': ['fb.review', 'support'],
    'survey': ['fb.survey'],
}


def stored_denied(values):
    """کلیدهایی که خودشان بسته شده‌اند (با تبدیل کلیدهای قدیمی)."""
    out = set()
    for key in values or []:
        for new in LEGACY.get(key, [key]):
            if new in LABELS:
                out.add(new)
    return out


def stored_grants(values):
    """دسترسی‌های «پیش‌فرض بسته» که مدیر کل صریحاً داده (در همان لیست با پیشوند + ذخیره می‌شوند)."""
    return {v[1:] for v in values or [] if isinstance(v, str) and v.startswith('+') and v[1:] in GRANT_KEYS}


def pack(closed, grants):
    """ساخت مقدار ذخیره‌شده در Employee.denied_sections."""
    return [k for k in ALL_KEYS if k in closed] + ['+' + k for k in ALL_KEYS if k in grants]


def denied_permissions(p: Principal | None):
    """همه‌ی دسترسی‌های عملاً بسته (خودشان یا بالادستشان) برای «مسئول آموزش»؛ برای بقیه لیست خالی."""
    if staff_role(p) != ROLE_OFFICER:
        return []
    return [k for k in ALL_KEYS if not can(p, k)]


def can(p: Principal | None, key: str) -> bool:
    """آیا این کاربر این دسترسی را دارد؟ فقط «مسئول آموزش» می‌تواند محدود باشد."""
    if staff_role(p) != ROLE_OFFICER:
        return True
    raw = p.employee.denied_sections
    if stored_denied(raw).intersection(CHAIN[key]):
        return False
    need = GRANT_KEYS.intersection(CHAIN[key])
    return not need or need <= stored_grants(raw)


def denied_message(key):
    return f'مدیر کل دسترسی شما به «{PATHS[key]}» را بسته است.'


def require_perm(p: Principal | None, *keys):
    """اگر هیچ‌کدام از کلیدها باز نباشد ۴۰۳."""
    if not any(can(p, k) for k in keys):
        raise forbidden(denied_message(keys[0]))


# ---------------------------------------------------------------------------
# قفل بر اساس آدرس API
# (الگوی آدرس، روش‌ها، کلیدها): اولین تطابق برنده است؛ داشتن «یکی» از کلیدها کافی است.
# ---------------------------------------------------------------------------
_GET = ('GET', 'HEAD')
_POST = ('POST',)
_EDIT = ('PUT', 'PATCH')
_DEL = ('DELETE',)
_CM = r'^/api/classmgmt/'
_FB = r'^/api/feedback/class-survey/'

_RULES = [
    # امور مالی
    (r'^/api/finance/fee-sheet/$', _POST, ('finance.calc',)),
    (r'^/api/finance/', None, ('finance',)),
    # مدرسین و متقاضیان (خواندن فهرست مدرسین داخل خود مسیر محدود می‌شود، چون فرم کلاس هم به آن نیاز دارد)
    (r'^/api/core/employees/', _EDIT, ('hr.teachers.edit',)),
    (r'^/api/core/employees/', _DEL, ('hr.teachers.delete',)),
    (r'^/api/core/teacher-applicants/\d+/approve/', _POST, ('hr.applicants.approve',)),
    (r'^/api/core/teacher-applicants/', _GET, ('hr.applicants',)),
    (r'^/api/core/teacher-applicants/', _POST + _EDIT, ('hr.applicants.add',)),
    (r'^/api/core/teacher-applicants/', _DEL, ('hr.applicants.reject',)),
    (_CM + r'teacher-permissions/', None, ('hr.teachers.perm',)),
    (r'^/api/core/my-profile/', _EDIT, ('account.edit',)),
    # اعضا و محرومیت (مسیر عمومی verify آزاد است)
    (r'^/api/members/\d+/ban/', _POST, ('bans.add',)),
    (r'^/api/members/\d+/unban/', _POST, ('bans.remove',)),
    (r'^/api/members/(\d+/)?$', _GET, ('hr.members', 'edu.records')),
    (r'^/api/members/\d+/$', _EDIT, ('hr.members.edit',)),
    # بانک سؤال
    (_CM + r'questions/bulk/', _POST, ('edu.qbank.import',)),
    (_CM + r'questions/', _GET, ('edu.qbank',)),
    (_CM + r'questions/', _POST, ('edu.qbank.add',)),
    (_CM + r'questions/', _EDIT, ('edu.qbank.edit',)),
    (_CM + r'questions/', _DEL, ('edu.qbank.delete',)),
    (_CM + r'question-submissions/\d+/approve/', _POST, ('edu.qbank.requests.approve',)),
    (_CM + r'question-submissions/\d+/reject/', _POST, ('edu.qbank.requests.reject',)),
    (_CM + r'question-submissions/', _GET, ('edu.qbank.requests',)),
    (_CM + r'question-submissions/', _EDIT, ('edu.qbank.requests.approve',)),
    (_CM + r'question-submissions/', _DEL, ('edu.qbank.requests.reject',)),
    # دپارتمان شعبه و درس
    (_CM + r'branch-departments/', _POST + _EDIT + _DEL, ('edu.departments.toggle',)),
    (_CM + r'lessons/', _POST, ('edu.lessons.add',)),
    (_CM + r'lessons/', _EDIT, ('edu.lessons.edit',)),
    (_CM + r'lessons/', _DEL, ('edu.lessons.delete',)),
    # کلاس و سمینار (ویرایش کلاس/سمینار داخل خود مسیر و فیلدبه‌فیلد بررسی می‌شود)
    (_CM + r'(classes|seminars)/\d+/enroll/', _POST, ('edu.classes.students.add',)),
    (_CM + r'(classes|seminars)/\d+/students/', _GET,
     ('edu.classes.students', 'edu.classes.print', 'edu.classes.excel', 'edu.scores')),
    (_CM + r'classes/\d+/attendance/', _GET, ('edu.attendance',)),
    (_CM + r'classes/\d+/attendance/', _POST, ('edu.attendance.save',)),
    (_CM + r'attendance/', None, ('edu.attendance',)),
    (_CM + r'classes/$', _POST, ('edu.classes.create',)),
    (_CM + r'classes/\d+/$', _EDIT, ('edu.classes',)),
    (_CM + r'classes/\d+/$', _DEL, ('edu.classes.delete',)),
    (_CM + r'seminars/$', _POST, ('edu.classes.seminar',)),
    (_CM + r'seminars/\d+/$', _EDIT, ('edu.classes',)),
    (_CM + r'seminars/\d+/$', _DEL, ('edu.classes.seminar_delete',)),
    # ثبت‌نام‌ها، سوابق و آزمون‌ها
    (_CM + r'enrollments/', _GET, ('edu.records', 'edu.scores', 'edu.classes.students')),
    (_CM + r'enrollments/', _EDIT, ('edu.scores.save',)),
    (_CM + r'enrollments/\d+/', _DEL, ('edu.classes.students.remove',)),
    (_CM + r'(placement|free)/records/', _GET, ('edu.records',)),
    (_CM + r'free/certificate/', _GET, ('edu.records.certificate',)),
    (_CM + r'certificate/enrollment/', _GET, ('edu.records.certificate',)),
    (_CM + r'exam/reset/', _POST, ('edu.records.reset',)),
    # اعلان و اطلاعیه (نوع مخاطب اعلان داخل مسیر بررسی می‌شود)
    (_CM + r'notifications/sent/', _GET, ('notices.history',)),
    (_CM + r'notifications/send/', _POST, ('notices',)),
    (_CM + r'announcements/', _GET, ('announce',)),
    (_CM + r'announcements/', _POST, ('announce.add',)),
    (_CM + r'announcements/', _EDIT, ('announce.edit',)),
    (_CM + r'announcements/', _DEL, ('announce.delete',)),
    # نظرسنجی کلاسی
    (_FB + r'classes/\d+/customize/', _POST + _DEL, ('fb.survey.customize',)),
    (_FB + r'class-questions/reorder/', _POST, ('fb.survey.edit',)),
    (_FB + r'class-questions/', _POST, ('fb.survey.add',)),
    (_FB + r'class-questions/', _EDIT, ('fb.survey.edit',)),
    (_FB + r'class-questions/', _DEL, ('fb.survey.delete',)),
    (_FB + r'(class-questions|customized-classes|summary|results|classes)/', _GET, ('fb.survey',)),
    # انتقادات/پیشنهادات/پشتیبانی بر اساس «نوع» مورد داخل مسیر بررسی می‌شوند (routers/feedback.py)
]
RULES = [(re.compile(pattern), methods, keys) for pattern, methods, keys in _RULES]

# بخش‌هایی که پیش‌تر فقط مدیر کل داشت و حالا اگر مدیر کل بدهد برای مسئول باز می‌شود
# (مسیرها با require_manager / read_open_write_manager محافظت می‌شوند؛ آن‌ها همین جدول را می‌پرسند)
_FS = r'^/api/feedback/'
_ANY = ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE')
_WRITE = ('POST', 'PUT', 'PATCH', 'DELETE')
_GRANT_RULES = [
    (_CM + r'analytics/$', _GET, 'reports.analytics'),
    (_CM + r'general-report/$', _GET + _POST, 'reports.general'),
    (_CM + r'slideshow/settings/$', _ANY, 'slideshow.settings'),
    (_CM + r'slides/', _ANY, 'slideshow.slides'),
    (_CM + r'rules/$', _WRITE, 'rules'),
    (r'^/api/logs/export/$', _GET, 'logs.export'),
    (r'^/api/logs/$', _GET, 'logs'),
    (_FS + r'class-survey/(questions/.*)?$', _WRITE, 'fb.template'),
    (_FS + r'general-surveys/(\d+/)?$', _WRITE, 'fb.general.edit'),
    (_FS + r'general-surveys/\d+/results/$', _GET, 'fb.general.results'),
]
GRANT_RULES = [(re.compile(pattern), methods, key) for pattern, methods, key in _GRANT_RULES]


def officer_granted(p: Principal | None, path: str, method: str) -> bool:
    """آیا مسئول آموزش برای این مسیرِ ویژه‌ی مدیر کل مجوز صریح دارد؟"""
    if staff_role(p) != ROLE_OFFICER:
        return False
    for pattern, methods, key in GRANT_RULES:
        if pattern.match(path) and method in methods:
            return can(p, key)
    return False


def blocked_message(p: Principal | None, path: str, method: str):
    """اگر این درخواست برای کاربر بسته است متن خطا، وگرنه None."""
    if staff_role(p) != ROLE_OFFICER:
        return None
    for pattern, methods, keys in RULES:
        if pattern.match(path) and (methods is None or method in methods):
            if any(can(p, k) for k in keys):
                return None
            return denied_message(keys[0])
    return None
