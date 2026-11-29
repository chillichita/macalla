"""videos.ai_title, added to ix_videos_search_trgm, which now skips the source label of a summary

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

OLD = ("translate(coalesce(title, '') || ' ' || coalesce(author, '') || ' ' || coalesce(transcript, '') || ' '"
       " || coalesce(ai_summary, '') || ' ' || coalesce(user_note, ''), 'ёЁ’ʼ', 'еЕ''''')")
NEW = ("translate(coalesce(title, '') || ' ' || coalesce(ai_title, '') || ' ' || coalesce(author, '') || ' '"
       " || coalesce(transcript, '') || ' '"
       " || regexp_replace(coalesce(ai_summary, ''), '^(По речи и описанию|По речи|По описанию): ', '') || ' '"
       " || coalesce(user_note, ''),"
       " 'ёЁ’ʼ', 'еЕ''''')")


def _recreate(expr: str) -> None:
    op.drop_index('ix_videos_search_trgm', table_name='videos')
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({expr}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')


def upgrade() -> None:
    op.add_column('videos', sa.Column('ai_title', sa.Text(), nullable=True))
    _recreate(NEW)


def downgrade() -> None:
    _recreate(OLD)
    op.drop_column('videos', 'ai_title')
