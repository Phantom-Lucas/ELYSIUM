import asyncio
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.core import AppError, now
from app.models import ImportJob, LibraryEntry, SteamLink
from app.steam import RealSteam, SteamGame, merge_import, parse_owned_games
from .conftest import write


def test_response_validation_preserves_unknown_empty():
    assert parse_owned_games({"response": {"game_count": 0}}) == []
    for payload in (
        {"response": {}},
        {"response": {"game_count": 2, "games": []}},
        {"response": {"game_count": 1, "games": [{"appid": 1, "name": "x", "playtime_forever": -1}]}},
    ):
        with pytest.raises(AppError):
            parse_owned_games(payload)


def test_import_merge_and_failure(client, app, register):
    user_id = register["id"]
    with app.state.db.session() as db:
        link = SteamLink(user_id=user_id, steam_id="76561198000000000")
        db.add(link)
        db.flush()
        job = ImportJob(
            user_id=user_id, steam_id=link.steam_id, link_revision=link.revision, idempotency_key=str(uuid4())
        )
        db.add(job)
        db.commit()
        counts = merge_import(db, job.id, [SteamGame(appid=105600, name="Terraria", playtime_forever=60)])
        assert counts["added"] == 1
    entry = client.get("/api/v1/library").json()["items"][0]
    write(
        client,
        "PATCH",
        "/library/" + entry["id"],
        {
            "expected_revision": 1,
            "display_name": "My Terraria",
            "hidden": True,
            "tags": "User exploration tags",
            "note": "User supplied game facts",
        },
    )
    with app.state.db.session() as db:
        link = db.get(SteamLink, user_id)
        job = ImportJob(
            user_id=user_id, steam_id=link.steam_id, link_revision=link.revision, idempotency_key=str(uuid4())
        )
        db.add(job)
        db.commit()
        merge_import(db, job.id, [SteamGame(appid=105600, name="Terraria", playtime_forever=120)])
        entry = db.scalar(select(LibraryEntry).where(LibraryEntry.user_id == user_id))
        assert entry.display_name == "My Terraria" and entry.hidden
        details = client.get("/api/v1/library/" + entry.id).json()
        assert details["platform_data"]["playtime_minutes"] == 120
        assert {fact["type"]: fact["value"] for fact in details["facts"]}[
            "user_note"
        ] == "User supplied game facts"
        assert len(list(db.scalars(select(LibraryEntry).where(LibraryEntry.user_id == user_id)))) == 1
        # A disconnected link fences an already fetched result.
        old = ImportJob(
            user_id=user_id, steam_id=link.steam_id, link_revision=link.revision, idempotency_key=str(uuid4())
        )
        db.add(old)
        db.commit()
        db.delete(link)
        db.commit()
        assert merge_import(db, old.id, [SteamGame(appid=620, name="Portal 2", playtime_forever=10)]) == {}
        assert db.get(ImportJob, old.id).status == "cancelled"


async def test_real_adapter_uses_public_host_and_validates(app):
    settings = app.state.settings.model_copy(update={"steam_web_api_key": "test-key"})

    def handler(request):
        assert request.url.host == "api.steampowered.com"
        assert request.headers["x-webapi-key"] == "test-key"
        assert "key" not in request.url.params
        return httpx.Response(
            200,
            json={
                "response": {
                    "game_count": 1,
                    "games": [{"appid": 620, "name": "Portal 2", "playtime_forever": 5}],
                }
            },
        )

    games = await RealSteam(settings, httpx.MockTransport(handler)).fetch_games("76561198000000000")
    assert games[0].appid == 620


async def test_real_adapter_reports_rejected_key_without_exposing_it(app):
    settings = app.state.settings.model_copy(update={"steam_web_api_key": "local-sensitive-key"})
    def handler(request):
        assert "key" not in request.url.params
        return httpx.Response(403)
    with pytest.raises(AppError) as caught:
        await RealSteam(settings, httpx.MockTransport(handler)).fetch_games("76561198000000000")
    assert caught.value.code == "STEAM_KEY_REJECTED"
    assert "local-sensitive-key" not in caught.value.message


async def test_openid_signature_and_replay_fields(app):
    settings = app.state.settings
    nonce = now().strftime("%Y-%m-%dT%H:%M:%SZ") + "nonce"
    claimed = "https://steamcommunity.com/openid/id/76561198000000000"
    return_to = "http://testserver/api/v1/integrations/steam/callback?state=example"
    fields = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.op_endpoint": "https://steamcommunity.com/openid/login",
        "openid.claimed_id": claimed,
        "openid.identity": claimed,
        "openid.return_to": return_to,
        "openid.response_nonce": nonce,
        "openid.assoc_handle": "example",
        "openid.signed": "op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "signature",
    }

    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:true\n")
        return httpx.Response(
            200,
            text="<XRDS><XRD><Service><Type>http://specs.openid.net/auth/2.0/signon</Type><URI>https://steamcommunity.com/openid/login</URI></Service></XRD></XRDS>",
        )

    adapter = RealSteam(settings, httpx.MockTransport(handler))
    assert (await adapter.verify_assertion(list(fields.items()), return_to))[0] == "76561198000000000"
    fields["openid.identity"] = claimed.replace("00000", "00001")
    with pytest.raises(AppError):
        await adapter.verify_assertion(list(fields.items()), return_to)


def test_callback_state_cannot_be_replayed(client, app, register):
    from urllib.parse import parse_qs, urlsplit

    class VerifiedSteam:
        async def verify_assertion(self, pairs, return_to):
            return "76561198000000000", "unique-test-nonce"

    app.state.steam = VerifiedSteam()
    linked = write(client, "POST", "/integrations/steam/link").json()
    return_to = parse_qs(urlsplit(linked["redirect_url"]).query)["openid.return_to"][0]
    state = parse_qs(urlsplit(return_to).query)["state"][0]
    url = "/api/v1/integrations/steam/callback?state=" + state
    callback = client.get(url, follow_redirects=False)
    assert callback.status_code == 303
    assert callback.headers["location"].endswith("/?page=import&steam=linked")
    assert client.get(url, follow_redirects=False).status_code == 400


def test_missing_key_does_not_fall_back_to_demo(client, app, register):
    with app.state.db.session() as db:
        db.add(SteamLink(user_id=register["id"], steam_id="76561198000000000"))
        db.commit()
    result = write(client, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "STEAM_NOT_CONFIGURED"
    assert client.get("/api/v1/library").json()["total"] == 0


def test_uint32_platform_values_are_not_truncated(client, app, register):
    with app.state.db.session() as db:
        link = SteamLink(user_id=register["id"], steam_id="76561198000000000")
        db.add(link)
        db.flush()
        job = ImportJob(
            user_id=register["id"],
            steam_id=link.steam_id,
            link_revision=link.revision,
            idempotency_key=str(uuid4()),
        )
        db.add(job)
        db.commit()
        merge_import(
            db, job.id, [SteamGame(appid=4294967295, name="Boundary fixture", playtime_forever=4294967295)]
        )
    result = client.get("/api/v1/library").json()["items"][0]
    assert result["platform_data"]["app_id"] == 4294967295
    assert result["platform_data"]["playtime_minutes"] == 4294967295
