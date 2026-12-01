from sqlalchemy import select

from app.main import seed_demo
from app.models import ImportJob, LibraryEntry, PlatformSnapshot, SteamLink, SuggestedQueue, User
from app.steam import DEMO_REFERENCE_GAMES, SteamGame, game_reference, merge_import
from .conftest import write


def test_user_game_facts_persist_separately_and_use_revision(client, app, register):
    created = write(
        client,
        "POST",
        "/library",
        {
            "display_name": "Custom game",
            "tags": "Exploration / Building",
            "manual_playtime_minutes": 90,
        },
    ).json()
    facts = {fact["type"]: fact["value"] for fact in created["facts"]}
    assert facts == {"user_tags": "Exploration / Building", "user_playtime_minutes": 90}
    changed = write(
        client,
        "PATCH",
        "/library/" + created["id"],
        {
            "expected_revision": created["revision"],
            "tags": "Puzzle",
            "note": "Short sessions",
        },
    )
    assert changed.status_code == 200
    again = client.get("/api/v1/library/" + created["id"]).json()
    assert again["platform_data"] is None
    assert {fact["type"]: fact["value"] for fact in again["facts"]}["user_note"] == "Short sessions"
    assert (
        write(
            client,
            "PATCH",
            "/library/" + created["id"],
            {
                "expected_revision": created["revision"],
                "note": "stale update",
            },
        ).status_code
        == 409
    )


def test_reference_demo_is_exact_and_idempotent(app, client):
    seed_demo(app)
    with app.state.db.session() as db:
        user = db.scalar(select(User).where(User.username == "demo"))
        entries = list(db.scalars(select(LibraryEntry).where(LibraryEntry.user_id == user.id)))
        assert len(entries) == 28
        assert sum(entry.ownership == "owned" for entry in entries) == 24
        snapshots = list(
            db.scalars(
                select(PlatformSnapshot).where(PlatformSnapshot.entry_id.in_([entry.id for entry in entries]))
            )
        )
        assert {snapshot.app_id: snapshot.name for snapshot in snapshots} == {
            game["app_id"]: game["name"] for game in DEMO_REFERENCE_GAMES
        }
        entries[0].display_name = "User edited name"
        entries[0].name_overridden = True
        identity = entries[0].id
        db.commit()
    seed_demo(app)
    with app.state.db.session() as db:
        assert db.get(LibraryEntry, identity).display_name == "User edited name"


def test_reference_upgrade_keeps_user_edits_and_archives_only_old_samples(app, client):
    from app.security import password_hasher

    with app.state.db.session() as db:
        user = User(username="demo", password_hash=password_hasher.hash("test-only-password"), is_demo=True)
        db.add(user)
        db.flush()
        db.add(SuggestedQueue(user_id=user.id))
        link = SteamLink(user_id=user.id, steam_id="demo-test-upgrade")
        db.add(link)
        db.flush()
        job = ImportJob(
            user_id=user.id,
            steam_id=link.steam_id,
            link_revision=link.revision,
            idempotency_key="initial-demo-library",
        )
        db.add(job)
        db.commit()
        merge_import(
            db,
            job.id,
            [
                SteamGame(appid=1174180, name="Red Dead Redemption 2", playtime_forever=60),
                SteamGame(appid=588650, name="Dead Cells", playtime_forever=20),
            ],
        )
        legacy = db.scalar(
            select(LibraryEntry).where(LibraryEntry.game_ref == game_reference(db, 1174180).id)
        )
        edited = db.scalar(select(LibraryEntry).where(LibraryEntry.game_ref == game_reference(db, 588650).id))
        edited.display_name, edited.name_overridden = "My custom game name", True
        legacy_id, edited_id = legacy.id, edited.id
        db.commit()
    seed_demo(app)
    with app.state.db.session() as db:
        assert db.get(LibraryEntry, legacy_id).archived
        changed = db.get(LibraryEntry, edited_id)
        assert not changed.archived and changed.display_name == "My custom game name"
