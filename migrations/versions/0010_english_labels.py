"""ix_videos_search_trgm skips the English source labels too

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

EXPR = ("translate(coalesce(title, '') || ' ' || coalesce(ai_title, '') || ' ' || coalesce(author, '') || ' '"
        " || coalesce(transcript, '') || ' '"
        " || regexp_replace(coalesce(ai_summary, ''), '^({labels}): ', '') || ' '"
        " || coalesce(user_note, ''),"
        " 'ёЁ’ʼ', 'еЕ''''')")
OLD = EXPR.format(labels='По речи и описанию|По речи|По описанию|За мовленням і описом|За мовленням|За описом')
NEW = EXPR.format(labels='По речи и описанию|По речи|По описанию|За мовленням і описом|За мовленням|За описом'
                         '|Based on speech and description|Based on speech|Based on the description')


def _recreate(expr: str) -> None:
    op.drop_index('ix_videos_search_trgm', table_name='videos')
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({expr}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')


def upgrade() -> None:
    _recreate(NEW)


def downgrade() -> None:
    _recreate(OLD)
