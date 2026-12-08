import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core import Settings
from app.main import create_app
from app.models import Base


@pytest.fixture
def app(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated PostgreSQL database")
    if not url.startswith("postgresql"):
        pytest.fail("Integration and transaction tests require real PostgreSQL")
    schema = "test_" + uuid4().hex
    administrative = create_engine(url)
    with administrative.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    scoped = make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    settings = Settings(
        database_url=scoped.render_as_string(hide_password=False),
        session_secret="test-secret-for-isolated-database-only-" + uuid4().hex,
        public_base_url="http://testserver",
        auto_create_schema=True,
        maintenance_interval_seconds=3600,
        app_mode="real",
        runtime_dir=tmp_path,
    )
    application = create_app(settings)

    async def no_public_metadata(_app_id):
        return {}

    application.state.game_metadata.fetch = no_public_metadata
    yield application
    application.state.db.engine.dispose()
    with administrative.begin() as connection:
        connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    administrative.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as value:
        yield value


def csrf(client):
    return {"X-CSRF-Token": client.get("/api/v1/auth/csrf").json()["csrf_token"]}


def write(client, method, path, body=None, **kwargs):
    headers = {**csrf(client), **kwargs.pop("headers", {})}
    return client.request(method, "/api/v1" + path, json=body, headers=headers, **kwargs)


@pytest.fixture
def register(client):
    response = write(
        client, "POST", "/auth/register", {"username": "player", "password": "correct-horse-2026"}
    )
    assert response.status_code == 201, response.text
    return response.json()
