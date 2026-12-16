"""videos.search_vector: weighted full-text search by word start in place of ix_videos_search_trgm

Revision ID: 0013
Revises: 0012
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None

LABELS = ('По речи и описанию|По речи|По описанию|За мовленням і описом|За мовленням|За описом'
          '|Based on speech and description|Based on speech|Based on the description')
WORDS = "setweight(to_tsvector('simple'::regconfig, translate(regexp_replace({expr}, '-(?=[0-9])', ' ', 'g'), 'ёЁ’ʼ''', 'еЕ')), '{weight}'::\"char\")"
VECTOR = " || ".join(WORDS.format(expr=expr, weight=weight) for expr, weight in (
    ("coalesce(title, '') || ' ' || coalesce(ai_title, '')", "A"),
    ("coalesce(author, '')", "B"),
    (f"regexp_replace(coalesce(ai_summary, ''), '^({LABELS}): ', '') || ' ' || coalesce(user_note, '')", "C"),
    ("coalesce(transcript, '')", "D"),
))
TRGM = ("translate(coalesce(title, '') || ' ' || coalesce(ai_title, '') || ' ' || coalesce(author, '') || ' '"
        f" || coalesce(transcript, '') || ' ' || regexp_replace(coalesce(ai_summary, ''), '^({LABELS}): ', '') || ' '"
        " || coalesce(user_note, ''), 'ёЁ’ʼ', 'еЕ''''')")


def upgrade() -> None:
    op.add_column('videos', sa.Column('search_vector', postgresql.TSVECTOR(),
                                      sa.Computed(VECTOR, persisted=True), nullable=True))
    op.create_index('ix_videos_search_vector', 'videos', ['search_vector'], unique=False, postgresql_using='gin')
    op.drop_index('ix_videos_search_trgm', table_name='videos')


def downgrade() -> None:
    op.create_index('ix_videos_search_trgm', 'videos', [sa.literal_column(f"({TRGM}) gin_trgm_ops")],
                    unique=False, postgresql_using='gin')
    op.drop_index('ix_videos_search_vector', table_name='videos')
    op.drop_column('videos', 'search_vector')
