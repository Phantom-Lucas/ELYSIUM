"""Extension dispatch tests. Fixtures are never installed in runtime Providers."""

from uuid import uuid4

from app.core import now
from app.schemas import (
    ChangePage, PersonalChange, PersonalContextResult, PersonalEditResult, PersonalItem,
    PersonalPolicies, PersonalPolicy, PersonalProposal, ProposalOutcome, ProposalPage,
)
from .conftest import write

ITEM = str(uuid4())
PROPOSAL = str(uuid4())
CHANGE = str(uuid4())
OPERATION = str(uuid4())


def proposal_payload():
    return {
        "proposal_id": PROPOSAL, "target": "global", "base_revision": 3, "proposal_revision": 1,
        "operations": [{"operation_id": OPERATION, "op": "replace", "item_id": ITEM,
                        "category": "玩法偏好", "before": "旧偏好", "after": "新偏好"}],
    }


class RecordingPersonal:
    available = True

    def __init__(self):
        self.calls = []

    def record(self, method, subject, *args):
        self.calls.append((method, subject, args))

    async def query_context(self, subject, scope, entry_id, categories, limit):
        self.record("query_context", subject, scope, entry_id, categories, limit)
        return PersonalContextResult(availability="available", revision=3, items=[PersonalItem(
            item_id=ITEM, scope=scope, library_entry_id=entry_id, category="玩法偏好", value="接口测试",
            revision=3, locked=False, updated_at=now(),
        )])

    async def edit_items(self, subject, body):
        self.record("edit_items", subject, body)
        return PersonalEditResult(revision=4, change_id=CHANGE)

    async def get_policy(self, subject):
        self.record("get_policy", subject)
        return PersonalPolicies(items=[PersonalPolicy(category="*", mode="per_category", revision=3)])

    async def set_policy(self, subject, body):
        self.record("set_policy", subject, body)
        return PersonalPolicy(category=body["category"], mode=body["mode"], revision=4)

    async def list_proposals(self, subject, cursor):
        self.record("list_proposals", subject, cursor)
        return ProposalPage(items=[PersonalProposal(**proposal_payload(), status="pending_review")])

    async def propose_update(self, subject, body):
        self.record("propose_update", subject, body)
        return ProposalOutcome(proposal_id=body.proposal_id, proposal_revision=1, status="pending_review")

    async def edit_proposal(self, subject, proposal_id, body):
        self.record("edit_proposal", subject, proposal_id, body)
        return ProposalOutcome(proposal_id=proposal_id, proposal_revision=2, status="pending_review")

    async def review_proposal(self, subject, proposal_id, revision, decision):
        self.record("review_proposal", subject, proposal_id, revision, decision)
        return ProposalOutcome(proposal_id=proposal_id, proposal_revision=revision,
                               status="applied" if decision == "accept" else "rejected")

    async def list_changes(self, subject, cursor):
        self.record("list_changes", subject, cursor)
        return ChangePage(items=[PersonalChange(change_id=CHANGE, target="global", revision=4,
                                               label="接口变更记录", created_at=now())])

    async def undo_change(self, subject, change_id, body):
        self.record("undo_change", subject, change_id, body)
        return PersonalEditResult(revision=5, change_id=CHANGE)


def operations(entry_id):
    edit = {"operation_id": OPERATION, "scope": "global", "expected_revision": 3,
            "category": "玩法偏好", "value": "新的内容"}
    return [
        ("GET", "/profile", None),
        ("GET", f"/games/{entry_id}", None),
        ("POST", "/items", edit),
        ("PATCH", f"/items/{ITEM}", edit),
        ("DELETE", f"/items/{ITEM}", edit),
        ("PATCH", f"/items/{ITEM}/lock", {"expected_revision": 3, "locked": True}),
        ("GET", "/policies", None),
        ("PATCH", "/policies", {"category": "*", "mode": "per_category", "expected_revision": 3}),
        ("GET", "/proposals", None),
        ("POST", "/proposals", proposal_payload()),
        ("PATCH", f"/proposals/{PROPOSAL}", {"proposal_revision": 1, "operations": proposal_payload()["operations"]}),
        ("POST", f"/proposals/{PROPOSAL}/review", {"proposal_revision": 2, "decision": "accept"}),
        ("GET", "/changes", None),
        ("POST", f"/changes/{CHANGE}/undo", edit),
    ]


def test_all_reserved_routes_report_unimplemented_with_valid_input(client, app, register):
    from app.integrations.unimplemented import UnimplementedPersonalInfo
    app.state.providers.personal_info = UnimplementedPersonalInfo()
    entry = write(client, "POST", "/library", {"display_name": "Contract fixture"}).json()
    for method, path, body in operations(entry["id"]):
        response = write(client, method, "/personal-info" + path, body)
        assert response.status_code == 501, (method, path, response.text)
        assert response.json()["error"]["code"] == "MODULE_NOT_IMPLEMENTED"
    assert client.get("/api/v1/library").json()["total"] == 1


def test_provider_dispatch_success_schemas_and_game_ownership(client, app, register):
    provider = RecordingPersonal()
    app.state.providers.personal_info = provider
    entry = write(client, "POST", "/library", {"display_name": "Contract fixture"}).json()
    for method, path, body in operations(entry["id"]):
        response = write(client, method, "/personal-info" + path, body)
        assert response.status_code == 200, (method, path, response.text)
    assert all(call[1].user_id == register["id"] for call in provider.calls)
    assert [call[2][0]["op"] for call in provider.calls if call[0] == "edit_items"] == ["add", "replace", "remove", "lock"]
    revision_call = next(call for call in provider.calls if call[0] == "edit_proposal")
    assert revision_call[2][0] == PROPOSAL and revision_call[2][1].proposal_revision == 1
    count = len(provider.calls)
    response = client.get("/api/v1/personal-info/games/" + str(uuid4()))
    assert response.status_code == 404 and len(provider.calls) == count
    invalid = write(client, "POST", "/personal-info/items", {
        "operation_id": OPERATION, "scope": "game", "expected_revision": 0, "value": "missing target",
    })
    assert invalid.status_code == 422 and len(provider.calls) == count
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
    invalid_policy = write(client, "PATCH", "/personal-info/policies", {
        "category": "玩法偏好", "mode": "per_category", "expected_revision": 0,
    })
    assert invalid_policy.status_code == 422 and len(provider.calls) == count
    foreign_target = {"operation_id": OPERATION, "scope": "game", "expected_revision": 3,
                      "library_entry_id": str(uuid4())}
    assert write(client, "DELETE", f"/personal-info/items/{ITEM}", foreign_target).status_code == 404
    assert write(client, "POST", f"/personal-info/changes/{CHANGE}/undo", foreign_target).status_code == 404
    duplicate = proposal_payload()["operations"] * 2
    assert write(client, "PATCH", f"/personal-info/proposals/{PROPOSAL}", {
        "proposal_revision": 1, "operations": duplicate,
    }).status_code == 422
    assert len(provider.calls) == count
    schema = client.get("/api/v1/openapi.json").json()
    endpoint = schema["paths"]["/api/v1/personal-info/proposals/{proposal_id}"]["patch"]
    assert endpoint["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/ProposalOutcome")
    assert endpoint["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
    assert endpoint["security"] == [{"SessionCookie": [], "CSRFToken": []}]
    assert schema["paths"]["/api/v1/integrations/steam/callback"]["get"]["responses"].get("303")
    assert client.get("/api/v1/docs").status_code == 200
