import base64

import pytest

from .conftest import write

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jB1kAAAAASUVORK5CYII="


def test_image_persistence_archive_restore_and_clear(client, register):
    created = write(client, "POST", "/library", {"display_name": "我的游戏", "background_image": PNG}).json()
    path = "/library/" + created["id"]
    assert next(f for f in created["facts"] if f["type"] == "user_background_image")["value"] == PNG
    archived = write(client, "PATCH", path, {"expected_revision": 1, "archived": True})
    assert archived.status_code == 200
    assert client.get("/api/v1/library").json()["total"] == 0
    stored = client.get("/api/v1/library?archived=true").json()["items"][0]
    assert stored["id"] == created["id"] and stored["facts"] == created["facts"]
    assert write(client, "PATCH", path, {"expected_revision": 1, "background_image": ""}).status_code == 409
    restored = write(client, "PATCH", path, {"expected_revision": 2, "archived": False}).json()
    assert not restored["archived"] and restored["facts"] == created["facts"]
    unchanged = write(client, "PATCH", path, {"expected_revision": 3, "background_image": None}).json()
    assert unchanged["facts"] == created["facts"]
    cleared = write(client, "PATCH", path, {"expected_revision": 4, "background_image": ""}).json()
    assert not any(f["type"] == "user_background_image" for f in cleared["facts"])


def test_image_larger_than_one_mib_is_supported(client, register):
    # A valid PNG with trailing padding remains below the new 5 MiB limit.
    content = base64.b64decode(PNG.split(",")[1]) + b"\x00" * 1048576
    image = "data:image/png;base64," + base64.b64encode(content).decode()
    saved = write(client, "POST", "/library", {"display_name": "Large background", "background_image": image})
    assert saved.status_code == 201
    entry = client.get("/api/v1/library/" + saved.json()["id"]).json()
    assert next(f["value"] for f in entry["facts"] if f["type"] == "user_background_image") == image


@pytest.mark.parametrize("image", [
    "https://example.com/game.png",
    "data:image/svg+xml;base64,PHN2Zy8+",
    "data:image/png;base64,broken!",
    "data:image/jpeg;base64," + PNG.split(",")[1],
    "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 5242880).decode(),
])
def test_reject_invalid_or_oversize_image_without_changes(client, register, image):
    created = write(client, "POST", "/library", {"display_name": "No bad image"}).json()
    response = write(client, "PATCH", "/library/" + created["id"], {
        "expected_revision": 1, "background_image": image,
    })
    assert response.status_code == 422
    saved = client.get("/api/v1/library/" + created["id"]).json()
    assert saved["revision"] == 1 and saved["facts"] == []
