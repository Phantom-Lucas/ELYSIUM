import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import now
from app.integrations.contracts import Subject
from app.models import (
    ImportJob,
    PersonalRecordChange,
    PersonalRecordItem,
    PersonalRecordOperation,
    PersonalRecordPolicy,
    PersonalRecordProposal,
    PersonalRecordSet,
    SteamLink,
)
from app.personal_records import StoredPersonalInfo
from app.steam import SteamGame, merge_import

from .conftest import write


def game(client, app_id=None):
    body = {"display_name": "Personal record game"}
    if app_id:
        body["steam_app_id"] = app_id
    result = write(client, "POST", "/library", body)
    assert result.status_code == 201, result.text
    return result.json()


def context(client, entry=None):
    result = client.get("/api/v1/personal-info/" + ("games/" + entry["id"] if entry else "profile"))
    assert result.status_code == 200, result.text
    return result.json()


def edit_body(entry=None, revision=0, value="chapter one", category="当前进度", **extras):
    return {"operation_id": str(uuid4()), "scope": "game" if entry else "global",
            "library_entry_id": entry["id"] if entry else None, "expected_revision": revision,
            "category": category, "value": value, **extras}


def add(client, entry=None, value="chapter one", category="当前进度"):
    result = write(client, "POST", "/personal-info/items", edit_body(entry, context(client, entry)["revision"], value, category))
    assert result.status_code == 200, result.text
    return result.json()


def proposal(entry, revision, item=None, value="chapter two"):
    return {"proposal_id": str(uuid4()), "target": "game" if entry else "global",
            "library_entry_id": entry["id"] if entry else None, "base_revision": revision, "proposal_revision": 1,
            "operations": [{"operation_id": str(uuid4()), "op": "replace" if item else "add",
                            "item_id": item["item_id"] if item else None,
                            "temporary_id": None if item else "new-record", "category": "当前进度",
                            "before": item["value"] if item else None, "after": value}],
            "evidence_refs": [{"source_id": str(uuid4()), "kind": "user", "excerpt": "I reached chapter two",
                               "retrieved_at": now().isoformat()}]}


def set_policy(client, category="*", mode="review", revision=0):
    result = write(client, "PATCH", "/personal-info/policies", {
        "category": category, "mode": mode, "expected_revision": revision,
    })
    assert result.status_code == 200, result.text
    return result.json()


def test_free_notes_have_separate_scoped_limits_and_validate_their_shape(client, register):
    entry = game(client)
    add(client, value="既有备注", category="以前自定义的分类")
    for scope, limit in [(None, 5), (entry, 3)]:
        invalid = write(client, "POST", "/personal-info/items",
                        edit_body(scope, context(client, scope)["revision"], "无标题", "自由条目"))
        assert invalid.status_code == 422
        for index in range(limit):
            result = add(client, scope, {"title": f"条目{index}", "detail": "长期约束"}, "自由条目")
        full = context(client, scope)
        over = write(client, "POST", "/personal-info/items", edit_body(
            scope, full["revision"], {"title": "超额", "detail": "长期约束"}, "自由条目",
        ))
        assert over.status_code == 422 and "FREE_NOTE_LIMIT" in over.text
        item = result["item"]
        changed = write(client, "PATCH", f"/personal-info/items/{item['item_id']}", edit_body(
            scope, item["revision"], {"title": "更新后", "detail": "修改旧条目"}, "自由条目",
        ))
        assert changed.status_code == 200
        assert len([item for item in context(client, scope)["items"] if item["category"] == "自由条目"]) == limit
    assert any(item["value"] == "既有备注" for item in context(client)["items"])


def test_manual_records_persist_and_platform_reimport_never_overwrites(client, app, register):
    entry = game(client, 105600)
    for category, value in [("游玩状态", "游玩中"), ("当前章节", "困难模式"), ("当前进度", "已击败毁灭者"), ("当前目标", "准备双子魔眼")]:
        result = add(client, entry, value, category)
        assert result["item"]["sources"][0]["kind"] == "user"
        assert result["item"]["updated_at"]
    before = context(client, entry)
    # A new service instance reads the database, not a process-local cache.
    app.state.providers.personal_info = StoredPersonalInfo(app.state.db)
    assert context(client, entry) == before
    with app.state.db.session() as db:
        link = SteamLink(user_id=register["id"], steam_id="76561198000000000")
        db.add(link)
        db.flush()
        job = ImportJob(user_id=register["id"], steam_id=link.steam_id, link_revision=link.revision, idempotency_key=str(uuid4()))
        db.add(job)
        db.commit()
        merge_import(db, job.id, [SteamGame(appid=105600, name="Terraria", playtime_forever=9999)])
    assert context(client, entry) == before
    assert client.get("/api/v1/library/" + entry["id"]).json()["platform_data"]["playtime_minutes"] == 9999


def test_edit_lock_remove_idempotency_and_conflicts(client, register):
    entry = game(client)
    body = edit_body(entry)
    first = write(client, "POST", "/personal-info/items", body).json()
    item = first["item"]
    assert write(client, "POST", "/personal-info/items", body).json()["status"] == "duplicate"
    assert write(client, "POST", "/personal-info/items", {**body, "value": "different"}).status_code == 409
    locked = write(client, "PATCH", f"/personal-info/items/{item['item_id']}/lock", {"expected_revision": item["revision"], "locked": True})
    assert locked.status_code == 200 and locked.json()["item"]["locked"]
    stale = write(client, "PATCH", f"/personal-info/items/{item['item_id']}", edit_body(entry, item["revision"], "chapter two"))
    assert stale.status_code == 409
    changed = write(client, "PATCH", f"/personal-info/items/{item['item_id']}", edit_body(entry, locked.json()["item"]["revision"], "chapter two"))
    assert changed.status_code == 200  # A user may explicitly edit a locked record.
    removed = write(client, "DELETE", f"/personal-info/items/{item['item_id']}", edit_body(entry, changed.json()["item"]["revision"]))
    assert removed.status_code == 200
    assert context(client, entry)["items"] == []
    assert write(client, "POST", "/personal-info/items", edit_body(entry, context(client, entry)["revision"], " ")).status_code == 422


def test_cross_user_and_cross_game_edits_proposals_history_and_policies_are_isolated(client, app, register):
    entry = game(client)
    item = add(client, entry)["item"]
    set_policy(client)
    body = proposal(entry, context(client, entry)["revision"], item)
    proposed = write(client, "POST", "/personal-info/proposals", body).json()
    change = client.get("/api/v1/personal-info/changes").json()["items"][0]
    other = TestClient(app)
    write(other, "POST", "/auth/register", {"username": "other", "password": "another-password-2026"})
    assert other.get("/api/v1/personal-info/games/" + entry["id"]).status_code == 404
    assert write(other, "PATCH", "/personal-info/items/" + item["item_id"], edit_body(revision=item["revision"])).status_code == 404
    assert write(other, "PATCH", f"/personal-info/items/{item['item_id']}/lock", {"expected_revision": item["revision"], "locked": False}).status_code == 404
    assert write(other, "POST", f"/personal-info/changes/{change['change_id']}/undo", edit_body()).status_code == 404
    assert write(other, "POST", f"/personal-info/proposals/{proposed['proposal_id']}/review", {"proposal_revision": 1, "decision": "accept"}).status_code == 404
    assert other.get("/api/v1/personal-info/changes").json()["items"] == []
    assert other.get("/api/v1/personal-info/proposals").json()["items"] == []
    assert other.get("/api/v1/personal-info/policies").json()["items"][0]["mode"] == "manual"
    another = game(client)
    assert write(client, "PATCH", "/personal-info/items/" + item["item_id"], edit_body(another, item["revision"])).status_code == 404
    assert context(client, entry)["items"][0]["value"] == "chapter one"


def test_undo_preserves_later_changes_and_restores_removed_items(client, register):
    entry = game(client)
    first = add(client, entry)
    item = first["item"]
    changed = write(client, "PATCH", f"/personal-info/items/{item['item_id']}", edit_body(entry, item["revision"], "chapter two")).json()
    # Even with a fresh container revision, undo cannot clobber a newer value of the same item.
    denied = write(client, "POST", f"/personal-info/changes/{first['change_id']}/undo", edit_body(entry, context(client, entry)["revision"]))
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "UNDO_CONFLICT"
    add(client, entry, "a separate goal", "当前目标")
    body = edit_body(entry, context(client, entry)["revision"])
    undone = write(client, "POST", f"/personal-info/changes/{changed['change_id']}/undo", body)
    assert undone.status_code == 200
    assert write(client, "POST", f"/personal-info/changes/{changed['change_id']}/undo", body).json()["status"] == "duplicate"
    items = context(client, entry)["items"]
    assert {i["category"]: i["value"] for i in items} == {"当前进度": "chapter one", "当前目标": "a separate goal"}
    item = next(i for i in items if i["item_id"] == item["item_id"])
    removed = write(client, "DELETE", f"/personal-info/items/{item['item_id']}", edit_body(entry, item["revision"])).json()
    assert write(client, "POST", f"/personal-info/changes/{removed['change_id']}/undo", edit_body(entry, context(client, entry)["revision"])).status_code == 200
    assert len(context(client, entry)["items"]) == 2


def test_review_edit_accept_and_duplicate_apply_are_transactional(client, register):
    entry = game(client)
    item = add(client, entry)["item"]
    set_policy(client)
    body = proposal(entry, context(client, entry)["revision"], item)
    result = write(client, "POST", "/personal-info/proposals", body)
    assert result.status_code == 200 and result.json()["status"] == "pending_review"
    assert context(client, entry)["items"][0]["value"] == "chapter one"
    edited = write(client, "PATCH", f"/personal-info/proposals/{body['proposal_id']}", {
        "proposal_revision": 1, "operations": [{**body["operations"][0], "after": "confirmed chapter two"}],
    })
    assert edited.status_code == 200 and edited.json()["proposal_revision"] == 2
    accepted = write(client, "POST", f"/personal-info/proposals/{body['proposal_id']}/review", {"proposal_revision": 2, "decision": "accept"})
    assert accepted.status_code == 200 and accepted.json()["status"] == "applied"
    assert context(client, entry)["items"][0]["value"] == "confirmed chapter two"
    count = len(client.get("/api/v1/personal-info/changes").json()["items"])
    assert write(client, "POST", f"/personal-info/proposals/{body['proposal_id']}/review", {"proposal_revision": 2, "decision": "accept"}).json()["status"] == "duplicate"
    assert write(client, "POST", "/personal-info/proposals", body).json()["status"] == "duplicate"
    assert len(client.get("/api/v1/personal-info/changes").json()["items"]) == count


def test_manual_category_policy_locks_and_revision_conflicts_stop_auto_updates(client, register):
    entry = game(client)
    item = add(client, entry)["item"]
    body = proposal(entry, context(client, entry)["revision"], item)
    assert write(client, "POST", "/personal-info/proposals", body).json()["status"] == "manual_required"
    set_policy(client, mode="per_category")
    set_policy(client, category="当前进度", mode="automatic")
    body = proposal(entry, context(client, entry)["revision"], item)
    assert write(client, "POST", "/personal-info/proposals", body).json()["status"] == "applied"
    item = context(client, entry)["items"][0]
    write(client, "PATCH", f"/personal-info/items/{item['item_id']}/lock", {"expected_revision": item["revision"], "locked": True})
    body = proposal(entry, context(client, entry)["revision"], context(client, entry)["items"][0], "chapter three")
    result = write(client, "POST", "/personal-info/proposals", body).json()
    assert result["status"] == "conflict" and result["conflicts"][0]["code"] == "ITEM_LOCKED"
    assert context(client, entry)["items"][0]["value"] == "chapter two"
    assert write(client, "PATCH", "/personal-info/policies", {"category": "*", "mode": "automatic", "expected_revision": 0}).status_code == 409


def test_rechecking_before_review_rejects_stale_proposal_without_partial_writes(client, register):
    entry = game(client)
    item = add(client, entry)["item"]
    set_policy(client)
    body = proposal(entry, context(client, entry)["revision"], item)
    write(client, "POST", "/personal-info/proposals", body)
    write(client, "PATCH", f"/personal-info/items/{item['item_id']}", edit_body(entry, item["revision"], "new manual progress"))
    outcome = write(client, "POST", f"/personal-info/proposals/{body['proposal_id']}/review", {"proposal_revision": 1, "decision": "accept"}).json()
    assert outcome["status"] == "conflict"
    assert context(client, entry)["items"][0]["value"] == "new manual progress"
    fresh = proposal(entry, context(client, entry)["revision"], context(client, entry)["items"][0])
    fresh["operations"].append({"operation_id": str(uuid4()), "op": "replace", "item_id": str(uuid4()), "after": "bad"})
    result = write(client, "POST", "/personal-info/proposals", fresh).json()
    assert result["status"] == "conflict"
    assert context(client, entry)["items"][0]["value"] == "new manual progress"


def test_parallel_adds_cannot_overwrite_or_duplicate_context_revision(client, app, register):
    entry = game(client)
    clients = [TestClient(app), TestClient(app)]
    for other in clients:
        other.cookies.update(client.cookies)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda other: write(other, "POST", "/personal-info/items", edit_body(entry)), clients))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert context(client, entry)["revision"] == 1
    assert len(context(client, entry)["items"]) == 1


def test_game_deletion_and_account_deletion_export_lifecycle(client, app, register):
    entry = game(client)
    add(client, entry, "private game progress")
    add(client, value="private global preference", category="玩法偏好")
    set_policy(client)
    job = write(client, "POST", "/me/exports").json()
    for _ in range(100):
        result = client.get("/api/v1/me/exports/" + job["id"]).json()
        if result["status"] == "succeeded":
            break
        time.sleep(.01)
    exported = client.get(result["download_url"]).json()["personal_info"]
    assert exported["availability"] == "available" and len(exported["data"]["records"]) == 2
    assert write(client, "DELETE", f"/library/{entry['id']}?expected_revision=1").status_code == 204
    assert client.get("/api/v1/personal-info/games/" + entry["id"]).status_code == 404
    assert len(client.get("/api/v1/personal-info/changes").json()["items"]) == 1
    deletion = write(client, "DELETE", "/me", {"password": "correct-horse-2026"}).json()
    for _ in range(100):
        result = client.get("/api/v1/me/deletion-status", params={"job_id": deletion["id"]},
                            headers={"Authorization": "Bearer " + deletion["status_token"]}).json()
        if result["status"] == "completed":
            break
        time.sleep(.01)
    assert result["status"] == "completed"
    with app.state.db.session() as db:
        for model in (PersonalRecordSet, PersonalRecordItem, PersonalRecordChange, PersonalRecordOperation, PersonalRecordPolicy, PersonalRecordProposal):
            assert db.scalar(select(func.count()).select_from(model)) == 0


async def test_agent_context_is_bounded_but_screen_reads_all_entries(client, app, register):
    entry = game(client)
    for i in range(21):
        add(client, entry, "record " + str(i))
    assert len(context(client, entry)["items"]) == 21
    subject = Subject(register["id"], "test-context")
    result = await app.state.providers.personal_info.query_context(subject, "game", entry["id"], [], 20)
    assert len(result.items) == 20
