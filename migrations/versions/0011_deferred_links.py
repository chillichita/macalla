"""deferred_links: links the rate limit refused

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'deferred_links',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_deferred_links_user_id_users', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='pk_deferred_links'),
    )
    op.create_index('ix_deferred_links_user_id_id', 'deferred_links', ['user_id', 'id'])


def downgrade() -> None:
    op.drop_table('deferred_links')
