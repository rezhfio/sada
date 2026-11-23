"""section access: general survey, placement exam, free exam

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

_T = 'academic_calendar_sectionaccess'


def upgrade():
    # سه کلید تازه؛ پیش‌فرض همه روشن
    for col in ('general_survey', 'placement_exam', 'free_exam'):
        op.add_column(_T, sa.Column(col, sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    for col in ('free_exam', 'placement_exam', 'general_survey'):
        op.drop_column(_T, col)
