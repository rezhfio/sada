"""section access

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    # جدول «دسترسی به بخش‌ها» برای هر (دوره، شعبه)
    op.create_table(
        'academic_calendar_sectionaccess',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('term_id', sa.Integer(), sa.ForeignKey('academic_calendar_academicterm.id', ondelete='CASCADE'), nullable=False),
        sa.Column('branch', sa.String(150), nullable=False),
        sa.Column('finance', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('attendance', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('certificate', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('exam', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('survey', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('prev_classes', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index('academic_calendar_sectionaccess_term_id_branch_uniq', 'academic_calendar_sectionaccess',
                    ['term_id', 'branch'], unique=True)


def downgrade():
    op.drop_index('academic_calendar_sectionaccess_term_id_branch_uniq', table_name='academic_calendar_sectionaccess')
    op.drop_table('academic_calendar_sectionaccess')
