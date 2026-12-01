from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select

from app.models import DeletionJob, DeletionMarker, User
from app.privacy import maintenance
from .conftest import write


def test_initial_migration_roundtrip(app, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", app.state.settings.database_url)
    configuration = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(configuration, "head")
    tables = inspect(app.state.db.engine).get_table_names()
    assert "users" in tables and "suggested_queue_items" in tables
    assert "personal_record_items" in tables and "personal_record_proposals" in tables
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.models import Base

    with app.state.db.engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    command.downgrade(configuration, "base")
    assert inspect(app.state.db.engine).get_table_names() == ["alembic_version"]
    command.upgrade(configuration, "head")


async def test_independent_journal_replays_after_restore(client, app, register):
    user_id = register["id"]
    with app.state.db.session() as db:
        old_user = db.get(User, user_id)
        old_hash = old_user.password_hash
    deletion = write(client, "DELETE", "/me", {"password": "correct-horse-2026"})
    assert deletion.status_code == 202
    # Finish idempotent work, then simulate restoring an older DB without deletion markers.
    await maintenance(app)
    with app.state.db.session() as db:
        for row in db.scalars(select(DeletionJob)):
            db.delete(row)
        for row in db.scalars(select(DeletionMarker)):
            db.delete(row)
        db.add(User(id=user_id, username="restored-player", password_hash=old_hash))
        db.commit()
    await maintenance(app)
    with app.state.db.session() as db:
        assert db.get(User, user_id) is None
    assert (app.state.settings.runtime_dir / "deletions.jsonl").exists()
