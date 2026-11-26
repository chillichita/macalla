"""videos.llm_input_tokens, videos.llm_output_tokens: LLM usage per video (step 1.6)

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('videos', sa.Column('llm_input_tokens', sa.Integer(), nullable=True))
    op.add_column('videos', sa.Column('llm_output_tokens', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('videos', 'llm_output_tokens')
    op.drop_column('videos', 'llm_input_tokens')
