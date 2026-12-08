"""videos.number: each user's own numbering from 1

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa
from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('last_video_number', sa.Integer(), server_default='0', nullable=False))
    op.add_column('videos', sa.Column('number', sa.Integer()))
    op.execute(
        "UPDATE videos SET number = n.number FROM "
        "(SELECT id, row_number() OVER (PARTITION BY user_id ORDER BY id) AS number FROM videos) n "
        "WHERE videos.id = n.id")
    op.execute(
        "UPDATE users SET last_video_number = coalesce((SELECT max(number) FROM videos WHERE user_id = users.id), 0)")
    op.alter_column('videos', 'number', nullable=False)
    op.create_unique_constraint('uq_videos_user_id_number', 'videos', ['user_id', 'number'])
    # A repeated link must not spend a number; its 0 is never stored, ON CONFLICT drops that row.
    op.execute("""
        CREATE FUNCTION set_video_number() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- Lock first: the next statement then sees a same link committed while we waited.
            PERFORM 1 FROM users WHERE id = NEW.user_id FOR NO KEY UPDATE;
            UPDATE users SET last_video_number = last_video_number + 1
            WHERE id = NEW.user_id
              AND NOT EXISTS (SELECT 1 FROM videos WHERE user_id = NEW.user_id AND url_hash = NEW.url_hash)
            RETURNING last_video_number INTO NEW.number;
            NEW.number := coalesce(NEW.number, 0);
            RETURN NEW;
        END $$""")
    op.execute("CREATE TRIGGER videos_number BEFORE INSERT ON videos FOR EACH ROW EXECUTE FUNCTION set_video_number()")


def downgrade() -> None:
    op.execute("DROP TRIGGER videos_number ON videos")
    op.execute("DROP FUNCTION set_video_number()")
    op.drop_constraint('uq_videos_user_id_number', 'videos')
    op.drop_column('videos', 'number')
    op.drop_column('users', 'last_video_number')
