# -*- coding: utf-8 -*-
"""
منطق مشترک نظرسنجی‌ها (feedback/models.py و serializers.py جنگو):
نظرسنجیِ کلیِ تک‌رکوردی با سؤال‌های نمونه، سؤال‌های مؤثر یک کلاس، «عکس لحظه‌ای» پاسخ‌ها و اعتبارسنجی سؤال‌ها.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .common import MSG_BLANK, MSG_NULL, _MISSING, ApiError, Validator
from .models import ClassSurvey, ClassSurveyQuestion
from .vfields import _type_name

DEFAULT_CHOICE_OPTIONS = ['خیلی خوب', 'خوب', 'متوسط', 'بد', 'خیلی بد']
# سؤال‌های اولیه؛ فقط یک‌بار، موقع ساخته شدن نظرسنجی، اضافه می‌شوند
DEFAULT_SURVEY_QUESTIONS = [
    ('کیفیت تدریس مدرس را چگونه ارزیابی می‌کنید؟', 'choice', DEFAULT_CHOICE_OPTIONS),
    ('محتوای آموزشی ارائه‌شده تا چه حد کاربردی بود؟', 'choice', DEFAULT_CHOICE_OPTIONS),
    ('امکانات و فضای برگزاری کلاس را چگونه می‌بینید؟', 'choice', DEFAULT_CHOICE_OPTIONS),
    ('نظر یا پیشنهاد خود را برای بهبود کلاس‌ها بنویسید.', 'text', []),
]
MIN_OPTIONS, MAX_OPTIONS = 2, 10
MAX_TEXT_ANSWER_LENGTH = 2000


def load_survey(db: Session) -> ClassSurvey:
    """نظرسنجی کلی (pk=1)؛ اگر نبود با سؤال‌های نمونه ساخته می‌شود."""
    obj = db.get(ClassSurvey, 1)
    if obj is None:
        obj = ClassSurvey(id=1)
        db.add(obj)
        db.flush()
        for order, (text, kind, options) in enumerate(DEFAULT_SURVEY_QUESTIONS, start=1):
            db.add(ClassSurveyQuestion(survey_id=1, text=text, kind=kind, options=list(options), order=order))
        db.commit()
    return obj


def template_questions(db: Session):
    """سؤال‌های «قالب مشترک» به ترتیب نمایش."""
    load_survey(db)
    return list(db.scalars(select(ClassSurveyQuestion).where(ClassSurveyQuestion.survey_id == 1)
                           .order_by(ClassSurveyQuestion.order, ClassSurveyQuestion.id)))


def class_questions(db: Session, class_id):
    """سؤال‌های اختصاصیِ یک کلاس به ترتیب نمایش."""
    return list(db.scalars(select(ClassSurveyQuestion).where(ClassSurveyQuestion.class_obj_id == class_id)
                           .order_by(ClassSurveyQuestion.order, ClassSurveyQuestion.id)))


def effective_questions(db: Session, klass):
    """سؤال‌های نظرسنجیِ یک کلاس: اختصاصی، وگرنه قالب مشترک (کلاسِ نامشخص = قالب)."""
    if klass is not None:
        own = class_questions(db, klass.id)
        if own:
            return own
    return template_questions(db)


def question_out(q):
    return {'id': q.id, 'text': q.text, 'kind': q.kind, 'options': q.options, 'order': q.order}


def list_error(msg_key, message, status=400):
    """خطای validate() در DRF: پیام هر فیلد در یک لیست می‌آید."""
    return ApiError({msg_key: [message]}, status)


def snapshot_answers(questions, raw_answers):
    """
    پاسخ‌ها را با سؤال‌ها تطبیق می‌دهد و «عکس لحظه‌ای» آماده‌ی ذخیره برمی‌گرداند.
    خطا: ValueError(پیام)؛ فراخوان تصمیم می‌گیرد پیام در لیست بیاید یا نه.
    """
    by_id = {}
    for item in raw_answers:
        try:
            qid = int(item.get('question_id'))
        except (TypeError, ValueError, OverflowError):
            raise ValueError('شناسه‌ی سؤال نامعتبر است.')
        if qid in by_id:
            raise ValueError('پاسخ یک سؤال بیش از یک‌بار فرستاده شده است.')
        by_id[qid] = item.get('answer')
    valid_ids = {q.id for q in questions}
    if set(by_id) - valid_ids:
        raise ValueError('سؤالی که فرستاده شده در نظرسنجی وجود ندارد.')
    snapshot = []
    for q in questions:
        raw = by_id.get(q.id)
        answer = raw.strip() if isinstance(raw, str) else ''
        if q.kind == 'choice':
            if not answer:
                raise ValueError(f'لطفاً به سؤال «{q.text}» پاسخ دهید.')
            if answer not in q.options:
                raise ValueError(f'پاسخ سؤال «{q.text}» معتبر نیست.')
        elif len(answer) > MAX_TEXT_ANSWER_LENGTH:
            raise ValueError(f'پاسخ تشریحی حداکثر {MAX_TEXT_ANSWER_LENGTH} کاراکتر می‌تواند باشد.')
        snapshot.append({'question_id': q.id, 'question': q.text, 'kind': q.kind, 'answer': answer})
    return snapshot


def option_list(v: Validator, name):
    """ListField(child=CharField(max_length=200)) اختیاری؛ خطای هر آیتم با شماره‌ی آیتم می‌آید."""
    raw = v._raw(name)
    if raw is _MISSING:
        return
    if raw is None:
        v._error(name, MSG_NULL)
        return
    if not isinstance(raw, (list, tuple)):
        v._error(name, f'باید یک لیست از مقادیر ارسال شود اما یک «{_type_name(raw)}» دریافت شد.')
        return
    out, errors = [], {}
    for i, item in enumerate(raw):
        if item is None:
            errors[str(i)] = [MSG_NULL]
        elif isinstance(item, (bool, list, dict)):
            errors[str(i)] = ['یک رشته معتبر نیست.']
        else:
            text = str(item).strip()
            if not text:
                errors[str(i)] = [MSG_BLANK]
            elif len(text) > 200:
                errors[str(i)] = ['مطمعن شوید طول این مقدار بیشتر از 200 نیست.']
            else:
                out.append(text)
    if errors:
        v.errors[name] = errors
        return
    v.out[name] = out


def check_question_options(kind, options):
    """قاعده‌های گزینه‌ی سؤال (validate در سریالایزر): خروجی = گزینه‌های نهایی."""
    if kind == 'text':
        return []
    if len(options) < MIN_OPTIONS:
        raise list_error('options', f'سؤال تستی حداقل {MIN_OPTIONS} گزینه لازم دارد.')
    if len(options) > MAX_OPTIONS:
        raise list_error('options', f'سؤال تستی حداکثر {MAX_OPTIONS} گزینه می‌تواند داشته باشد.')
    if len(set(options)) != len(options):
        raise list_error('options', 'گزینه‌ها نباید تکراری باشند.')
    return options
