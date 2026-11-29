"""ix_videos_search_trgm: add the author and treat yo and the apostrophes as one sign each

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

OLD = ("coalesce(title, '') || ' ' || coalesce(transcript, '') || ' ' || coalesce(ai_summary, '')"
       " || ' ' || coalesce(user_note, '')")
NEW = ("translate(coalesce(title, '') || ' ' || coalesce(author, '') || ' ' || coalesce(transcript, '') || ' '"
       " || coalesce(ai_summary, '') || ' ' || coalesce(user_note, ''), 'ёЁ’ʼ', 'еЕ''''')")


def _recreate(expr: str) -> None:
    op.drop_index('ix_videos_search_trgm', table_name='videos')
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({expr}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')


def upgrade() -> None:
    _recreate(NEW)


def downgrade() -> None:
    _recreate(OLD)
