"""ix_videos_search_trgm: add title to the searched expression

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

OLD = "coalesce(transcript, '') || ' ' || coalesce(ai_summary, '') || ' ' || coalesce(user_note, '')"
NEW = "coalesce(title, '') || ' ' || " + OLD


def _recreate(expr: str) -> None:
    op.drop_index('ix_videos_search_trgm', table_name='videos')
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({expr}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')


def upgrade() -> None:
    _recreate(NEW)


def downgrade() -> None:
    _recreate(OLD)
