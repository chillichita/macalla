from alembic import context
from sqlalchemy import create_engine

from app.config import settings
from app.db.models import Base

config = context.config
# Alembic is sync: use psycopg even though Settings.db_url may be the API's asyncpg URL.
url = config.get_main_option("sqlalchemy.url") or settings.db_url.replace("+asyncpg", "+psycopg")

if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
