"""گواهینامه‌ی صادرشده با کد صحت‌سنجی (QR)

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'class_management_certificate',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(14), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('enrollment_id', sa.Integer(), sa.ForeignKey('class_management_enrollment.id', ondelete='CASCADE')),
        sa.Column('attempt_id', sa.Integer(), sa.ForeignKey('class_management_placementattempt.id', ondelete='CASCADE')),
        sa.Column('member_id', sa.Integer(), sa.ForeignKey('members_member.id', ondelete='CASCADE'), nullable=False),
        sa.Column('full_name', sa.String(300), nullable=False),
        sa.Column('national_id', sa.String(10), nullable=False),
        sa.Column('course', sa.String(300), nullable=False),
        sa.Column('branch', sa.String(100), nullable=False),
        sa.Column('class_type', sa.String(50), nullable=False),
        sa.Column('hours', sa.Integer()),
        sa.Column('start_date', sa.String(20)),
        sa.Column('end_date', sa.String(20)),
        sa.Column('issued_at', sa.DateTime(), nullable=False),
        sa.Column('revoked', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint('enrollment_id', name='uq_certificate_enrollment'),
        sa.UniqueConstraint('attempt_id', name='uq_certificate_attempt'),
    )
    op.create_index('ix_class_management_certificate_code', 'class_management_certificate', ['code'], unique=True)


def downgrade():
    op.drop_index('ix_class_management_certificate_code', table_name='class_management_certificate')
    op.drop_table('class_management_certificate')
