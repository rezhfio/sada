"""حذف جدول پیش‌ثبت‌نام و تقاضا

هشدار: این مایگریشن همه‌ی داده‌های جدول را برای همیشه پاک می‌کند.
قبل از اجرا از دیتابیس نسخه‌ی پشتیبان بگیرید.
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

T = 'class_management_preregistration'


def upgrade():
    op.drop_table(T)


def downgrade():
    op.create_table(T,
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('lesson_name', sa.String(length=200), nullable=False),
        sa.Column('department_name', sa.String(length=100), nullable=False),
        sa.Column('province', sa.String(length=100), nullable=False),
        sa.Column('branch', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('term_id', sa.Integer(), nullable=False),
        sa.Column('lesson_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['lesson_id'], ['class_management_lesson.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['member_id'], ['members_member.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['term_id'], ['academic_calendar_academicterm.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
