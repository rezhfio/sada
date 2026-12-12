"""officer extra branches: a training officer may be granted access to more than one branch

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('core_employee', sa.Column('extra_branches', sa.JSON(), nullable=False,
                                             server_default=sa.text("'[]'")))


def downgrade():
    op.drop_column('core_employee', 'extra_branches')
