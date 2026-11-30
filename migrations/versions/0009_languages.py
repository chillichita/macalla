"""users: languages that may be unchosen; videos.original_language; ix_videos_search_trgm skips Ukrainian labels

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

EXPR = ("translate(coalesce(title, '') || ' ' || coalesce(ai_title, '') || ' ' || coalesce(author, '') || ' '"
        " || coalesce(transcript, '') || ' '"
        " || regexp_replace(coalesce(ai_summary, ''), '^({labels}): ', '') || ' '"
        " || coalesce(user_note, ''),"
        " 'ёЁ’ʼ', 'еЕ''''')")
OLD = EXPR.format(labels='По речи и описанию|По речи|По описанию')
NEW = EXPR.format(labels='По речи и описанию|По речи|По описанию|За мовленням і описом|За мовленням|За описом')


def _recreate(expr: str) -> None:
    op.drop_index('ix_videos_search_trgm', table_name='videos')
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({expr}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')


def upgrade() -> None:
    op.alter_column('users', 'language', existing_type=sa.String(), nullable=True, server_default=None)
    # The old default was never a choice: the bot asks Telegram for the language again.
    op.execute("UPDATE users SET language = NULL")
    op.add_column('users', sa.Column('summary_language', sa.String(), nullable=True))
    op.add_column('videos', sa.Column('original_language', sa.String(), nullable=True))
    _recreate(NEW)


def downgrade() -> None:
    _recreate(OLD)
    op.drop_column('videos', 'original_language')
    op.drop_column('users', 'summary_language')
    op.execute("UPDATE users SET language = 'ru' WHERE language IS NULL")
    op.alter_column('users', 'language', existing_type=sa.String(), nullable=False, server_default='ru')
