"""سؤال بانک: فعال/غیرفعال (سؤال غیرفعال در آزمون‌ها نمی‌آید ولی در بانک می‌ماند)"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('class_management_question', sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column('class_management_question', 'is_active')
