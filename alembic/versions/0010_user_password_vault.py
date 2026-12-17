"""نسخه‌ی رمزنگاری‌شده‌ی رمز کارکنان (برای نمایش به مدیر کل)

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('auth_user', sa.Column('password_vault', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('auth_user', 'password_vault')
