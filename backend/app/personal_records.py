"""Transactional personal records. Steam import never writes these tables."""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import delete, func, select

from .core import AppError, digest, now, uid
from .models import (
    PersonalRecordChange as Change,
)
from .models import (
    PersonalRecordItem as Item,
)
from .models import (
    PersonalRecordOperation as Operation,
)
from .models import (
    PersonalRecordPolicy as Policy,
)
from .models import (
    PersonalRecordProposal as Proposal,
)
from .models import (
    PersonalRecordSet as RecordSet,
)
from .models import (
    User,
)
from .personal_claims import (
    excluded_preference_tags,
    free_note,
    free_note_limit,
    note_key,
    preference_tags,
)
from .profile_fields import (
    ENVIRONMENT,
    FREE_NOTE,
    GUIDE_HELP,
    PREFERENCE,
    PREFERENCE_CATEGORIES,
    PROFILE_PARTS,
    PROGRESS,
    canonical_category,
    combine_profile_values,
    profile_categories,
    profile_parts,
    valid_parts,
)
from .schemas import (
    ChangeOperation,
    ChangePage,
    ChangeProposal,
    EvidenceRef,
    PersonalChange,
    PersonalContextResult,
    PersonalEditResult,
    PersonalItem,
    PersonalPolicies,
    PersonalPolicy,
    PersonalProposal,
    PersonalUpdateNotice,
    ProposalOutcome,
    ProposalPage,
)
from .security import check_revision, owned_entry, utc


def encoded(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError) as error:
        raise AppError(422, "INVALID_RECORD", "个人记录必须是有效的文本或 JSON 数据") from error


def validate_value(category, value):
    if not isinstance(category, str) or not category.strip() or len(category) > 64:
        raise AppError(422, "INVALID_CATEGORY", "请输入 1～64 字的记录类别")
    if value is None or isinstance(value, str) and not value.strip():
        raise AppError(422, "EMPTY_RECORD", "请输入个人记录内容")
    if len(encoded(value)) > 8000:
        raise AppError(422, "RECORD_TOO_LARGE", "每条个人记录最多 8000 字符")
    if category.strip() == FREE_NOTE and not free_note(value):
        raise AppError(422, "INVALID_FREE_NOTE", "自由条目需要 1～32 字的标题和 1～240 字的内容")
    category = category.strip()
    if (category in {ENVIRONMENT, GUIDE_HELP} or category == PROGRESS and isinstance(value, dict)) and not valid_parts(
        category, value,
    ):
        raise AppError(422, "INVALID_PROFILE_FIELD", f"请填写有效的「{category}」内容")


def check_free_capacity(db, record, delta):
    if delta <= 0:
        return
    count = db.scalar(select(func.count()).select_from(Item).where(
        Item.record_set_id == record.id, Item.category == FREE_NOTE,
    ))
    limit = free_note_limit("game" if record.library_entry_id else "global")
    if count + delta > limit:
        raise AppError(422, "FREE_NOTE_LIMIT", f"本画像最多保留 {limit} 条自由条目，请合并或移除一条后再添加")


def snapshot(item):
    if item is None:
        return None
    return {
        "id": item.id, "category": item.category, "value": item.value, "revision": item.revision,
        "locked": item.locked, "sources": item.sources, "updated_at": utc(item.updated_at).isoformat(),
    }


def matches_snapshot(item, expected):
    current = snapshot(item)
    if current is None or expected is None:
        return current == expected
    # PostgreSQL may read the same instant back with a different session offset.
    return (
        datetime.fromisoformat(current["updated_at"]) == datetime.fromisoformat(expected["updated_at"])
        and current == {**expected, "updated_at": current["updated_at"]}
    )


def item_payload(record, item):
    return PersonalItem(
        item_id=item.id, scope="game" if record.library_entry_id else "global",
        library_entry_id=record.library_entry_id, category=item.category, value=item.value,
        revision=item.revision, locked=item.locked, sources=item.sources, updated_at=item.updated_at,
    )


def change_label(action, category, before, after):
    def brief(item):
        if item is None:
            return "无记录"
        value = item["value"]
        if item["category"] == FREE_NOTE and (note := free_note(value)):
            return f"{note.title}：{note.detail}"[:160]
        return (value if isinstance(value, str) else encoded(value)).replace("\n", " ")[:160]
    return f"{action}个人记录：{category}（{brief(before)} → {brief(after)}）"


class StoredPersonalInfo:
    available = True

    def __init__(self, database):
        self.database = database

    def user(self, db, subject):
        # One lock order for manual edits, proposals, deletion and Steam merges.
        user = db.scalar(select(User).where(User.id == subject.user_id).with_for_update())
        if not user or user.status != "active":
            raise AppError(401, "ACCOUNT_UNAVAILABLE", "账户不可用")
        return user

    def context(self, db, subject, scope, entry_id, create=False):
        entry_id = str(entry_id) if entry_id else None
        if scope not in {"global", "game"} or (scope == "game") != bool(entry_id):
            raise AppError(422, "INVALID_RECORD_SCOPE", "请选择整体画像或本人的游戏条目")
        if entry_id:
            owned_entry(db, subject.user_id, entry_id)
        key = entry_id or "global"
        record = db.scalar(select(RecordSet).where(RecordSet.user_id == subject.user_id, RecordSet.scope_key == key))
        if record is None and create:
            record = RecordSet(user_id=subject.user_id, scope_key=key, library_entry_id=entry_id, revision=0)
            db.add(record)
            db.flush()
        return record

    def owned_item(self, db, subject, item_id):
        row = db.execute(select(Item, RecordSet).join(RecordSet).where(
            Item.id == str(item_id), RecordSet.user_id == subject.user_id,
        )).first()
        if not row:
            raise AppError(404, "NOT_FOUND", "找不到该个人记录")
        return row

    def cached(self, db, subject, body):
        previous = db.scalar(select(Operation).where(
            Operation.user_id == subject.user_id, Operation.operation_id == str(body["operation_id"]),
        ))
        if previous:
            if previous.input_digest != digest(encoded(body)):
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同操作编号包含不同的个人记录修改")
            return PersonalEditResult.model_validate({**previous.result, "status": "duplicate"})
        return None

    def remember(self, db, subject, record, body, result):
        db.add(Operation(user_id=subject.user_id, record_set_id=record.id,
                         operation_id=str(body["operation_id"]), input_digest=digest(encoded(body)),
                         result=result.model_dump(mode="json")))

    def save_change(self, db, record, before, after, label):
        change = Change(record_set_id=record.id, before=before, after=after, label=label[:1000])
        db.add(change)
        db.flush()
        return change

    async def query_context(self, subject, scope, entry_id, categories, limit=20):
        with self.database.session() as db:
            self.user(db, subject)
            record = self.context(db, subject, scope, entry_id)
            if record is None:
                return PersonalContextResult(availability="empty", revision=0)
            statement = select(Item).where(Item.record_set_id == record.id)
            if categories:
                statement = statement.where(Item.category.in_(categories))
            # HTTP screens request 0 (all entries); Agent tools use a small bounded window.
            if limit:
                statement = statement.order_by(Item.updated_at.desc(), Item.id.desc()).limit(max(1, min(limit, 100)))
            else:
                statement = statement.order_by(Item.updated_at, Item.id)
            items = list(db.scalars(statement))
            if limit:
                items.reverse()
            return PersonalContextResult(availability="available" if items else "empty", revision=record.revision,
                                         items=[item_payload(record, item) for item in items])

    async def edit_items(self, subject, body):
        with self.database.session() as db:
            self.user(db, subject)
            body = {**body}
            op = body["op"]
            if op == "lock":
                body["operation_id"] = uid()
            cached = self.cached(db, subject, body)
            if cached:
                return cached
            item = None
            if op == "add":
                validate_value(body.get("category"), body.get("value"))
                record = self.context(db, subject, body["scope"], body.get("library_entry_id"), create=True)
                check_revision(record.revision, body["expected_revision"])
                check_free_capacity(db, record, int(body["category"].strip() == FREE_NOTE))
                if len(list(db.scalars(select(Item.id).where(Item.record_set_id == record.id).limit(500)))) >= 500:
                    raise AppError(422, "RECORD_LIMIT", "每个游戏或整体画像最多保留 500 条个人记录")
                item = Item(id=uid(), record_set_id=record.id, category=body["category"].strip(), value=body["value"],
                            locked=False, revision=record.revision + 1, sources=[], updated_at=now())
                before = None
                db.add(item)
            else:
                item, record = self.owned_item(db, subject, body["item_id"])
                if op != "lock":
                    target = self.context(db, subject, body["scope"], body.get("library_entry_id"))
                    if target is None or target.id != record.id:
                        raise AppError(404, "NOT_FOUND", "个人记录不属于指定游戏或画像")
                check_revision(item.revision, body["expected_revision"])
                before = snapshot(item)
                if op == "replace":
                    category = body.get("category") or item.category
                    validate_value(category, body.get("value"))
                    check_free_capacity(db, record, int(category.strip() == FREE_NOTE) - int(item.category == FREE_NOTE))
                    item.category, item.value = category.strip(), body["value"]
                elif op == "lock":
                    item.locked = body["locked"]
                elif op != "remove":
                    raise AppError(422, "INVALID_OPERATION", "不支持的个人记录操作")
            record.revision += 1
            if op == "remove":
                db.delete(item)
                after = None
            else:
                item.revision, item.updated_at = record.revision, now()
                if op != "lock":
                    item.sources = [{"source_id": str(body["operation_id"]), "kind": "user",
                                     "excerpt": str(body["value"])[:4000], "retrieved_at": now().isoformat(),
                                     "applicability": "玩家手动确认"}]
                after = snapshot(item)
            action = {"add": "添加", "replace": "修改", "remove": "移除", "lock": "锁定" if item.locked else "解锁"}[op]
            change = self.save_change(db, record, [{"id": item.id, "item": before}],
                                      [{"id": item.id, "item": after}], change_label(action, item.category, before, after))
            result = PersonalEditResult(revision=record.revision, change_id=change.id,
                                        item=None if after is None else item_payload(record, item))
            self.remember(db, subject, record, body, result)
            db.commit()
            return result

    async def get_policy(self, subject):
        with self.database.session() as db:
            self.user(db, subject)
            rows = list(db.scalars(select(Policy).where(Policy.user_id == subject.user_id).order_by(Policy.category)))
            items = [PersonalPolicy(category=row.category, mode=row.mode, revision=row.revision) for row in rows]
            if not any(row.category == "*" for row in rows):
                items.insert(0, PersonalPolicy(category="*", mode="manual", revision=0))
            return PersonalPolicies(items=items)

    async def set_policy(self, subject, body):
        with self.database.session() as db:
            self.user(db, subject)
            row = db.scalar(select(Policy).where(Policy.user_id == subject.user_id, Policy.category == body["category"]))
            check_revision(row.revision if row else 0, body["expected_revision"])
            if row is None:
                row = Policy(user_id=subject.user_id, category=body["category"], mode=body["mode"], revision=0)
                db.add(row)
            row.mode, row.revision = body["mode"], row.revision + 1
            result = PersonalPolicy(category=row.category, mode=row.mode, revision=row.revision)
            db.commit()
            return result

    def outcome(self, row, duplicate=False):
        return ProposalOutcome(proposal_id=row.id, status="duplicate" if duplicate else row.status,
                               proposal_revision=row.revision, change_id=row.change_id, conflicts=row.conflicts)

    def proposal_modes(self, db, subject, proposal):
        policies = {row.category: row.mode for row in db.scalars(select(Policy).where(Policy.user_id == subject.user_id))}
        master = policies.get("*", "manual")
        modes = []
        for operation in proposal.operations:
            category = operation.category
            if operation.item_id and operation.op != "add":
                item, _ = self.owned_item(db, subject, str(operation.item_id))
                category = item.category
            modes.append(policies.get(canonical_category(category), policies.get(category, "manual"))
                         if master == "per_category" else master)
            if operation.category and canonical_category(operation.category) != canonical_category(category):
                modes.append(policies.get(canonical_category(operation.category),
                                          policies.get(operation.category, "manual"))
                             if master == "per_category" else master)
            if FREE_NOTE in {category, operation.category}:
                modes.append("review")
        return modes

    def proposal_checks(self, db, record, proposal):
        if record.revision != proposal.base_revision:
            return [{"code": "REVISION_CONFLICT", "revision": record.revision}]
        touched = set()
        conflicts = []
        free_delta = 0
        count = len(list(db.scalars(select(Item.id).where(Item.record_set_id == record.id))))
        if count + sum(op.op == "add" for op in proposal.operations) - sum(op.op == "remove" for op in proposal.operations) > 500:
            raise AppError(422, "RECORD_LIMIT", "每个游戏或整体画像最多保留 500 条个人记录")
        for operation in proposal.operations:
            item_id = str(operation.item_id) if operation.item_id else operation.temporary_id
            if item_id in touched:
                raise AppError(422, "DUPLICATE_ITEM_OPERATION", "同一提案不能多次修改同一条目")
            touched.add(item_id)
            item = db.get(Item, str(operation.item_id)) if operation.item_id else None
            if operation.op == "add":
                validate_value(operation.category, operation.after)
                free_delta += operation.category.strip() == FREE_NOTE
                if item:
                    conflicts.append({"code": "ITEM_ALREADY_EXISTS"})
            elif item is None or item.record_set_id != record.id:
                conflicts.append({"code": "ITEM_NOT_FOUND"})
            elif item.locked:
                conflicts.append({"code": "ITEM_LOCKED", "item_id": item.id})
            elif item.value != operation.before:
                conflicts.append({"code": "VALUE_CONFLICT", "item_id": item.id})
            elif operation.op == "replace":
                category = operation.category or item.category
                validate_value(category, operation.after)
                free_delta += int(category.strip() == FREE_NOTE) - int(item.category == FREE_NOTE)
            elif operation.op == "remove":
                free_delta -= item.category == FREE_NOTE
        if not conflicts:
            check_free_capacity(db, record, free_delta)
        return conflicts

    def apply_proposal(self, db, record, row, proposal):
        before, after = [], []
        record.revision += 1
        sources = [source.model_dump(mode="json") for source in proposal.evidence_refs]
        for operation in proposal.operations:
            item = db.get(Item, str(operation.item_id)) if operation.item_id else None
            item_id = str(operation.item_id) if operation.item_id else uid()
            before.append({"id": item_id, "item": snapshot(item)})
            if operation.op == "remove":
                db.delete(item)
                after.append({"id": item_id, "item": None})
                continue
            if item is None:
                item = Item(id=item_id, record_set_id=record.id, category=operation.category, locked=False)
                db.add(item)
            item.category = (operation.category or item.category).strip()
            item.value, item.revision, item.sources, item.updated_at = operation.after, record.revision, sources, now()
            after.append({"id": item.id, "item": snapshot(item)})
        change = self.save_change(db, record, before, after, "；".join(
            change_label("采用建议修改", (new["item"] or old["item"])["category"], old["item"], new["item"])
            for old, new in zip(before, after)
        ))
        row.status, row.change_id = "applied", change.id

    async def propose_update(self, subject, proposal):
        with self.database.session() as db:
            self.user(db, subject)
            result = self.store_proposal(db, subject, proposal)
            db.commit()
            return result

    def store_proposal(self, db, subject, proposal, *, force_review=False):
        payload = proposal.model_dump(mode="json")
        existing = db.get(Proposal, str(proposal.proposal_id))
        if existing:
            if existing.user_id != subject.user_id:
                raise AppError(404, "NOT_FOUND", "找不到该提案")
            if existing.input_digest != digest(encoded(payload)):
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同提案编号包含不同修改")
            return self.outcome(existing, duplicate=True)
        if not proposal.evidence_refs or len(proposal.evidence_refs) > 20 or len(encoded(payload)) > 100000:
            raise AppError(422, "PROPOSAL_EVIDENCE_REQUIRED", "修改建议需要提供有限且可核对的消息依据")
        if proposal.proposal_revision != 1:
            raise AppError(422, "INVALID_PROPOSAL_REVISION", "新提案必须从版本 1 开始")
        record = self.context(db, subject, proposal.target, proposal.library_entry_id, create=True)
        row = Proposal(id=str(proposal.proposal_id), user_id=subject.user_id, record_set_id=record.id,
                       payload=payload, input_digest=digest(encoded(payload)), status="pending_review", revision=1,
                       conflicts=[])
        db.add(row)
        conflicts = self.proposal_checks(db, record, proposal)
        if conflicts:
            row.status, row.conflicts = "conflict", conflicts
        else:
            modes = self.proposal_modes(db, subject, proposal)
            if "manual" in modes:
                row.status = "manual_required"
            elif "review" not in modes and not force_review:
                self.apply_proposal(db, record, row, proposal)
        return self.outcome(row)

    def capture_turn(self, db, subject, entry_id, claims, message_id, message_time):
        """Called with the account locked and inside the task's result transaction."""
        policies = {row.category: row.mode for row in db.scalars(select(Policy).where(Policy.user_id == subject.user_id))}
        master = policies.get("*", "manual")
        if master == "manual" or not claims:
            return []
        categories = profile_categories({
            category for claim in claims
            for category in (PREFERENCE_CATEGORIES if claim.tag else [claim.category])
        })
        scope = "game" if entry_id else "global"
        record = self.context(db, subject, scope, entry_id)
        items = list(db.scalars(select(Item).where(
            Item.record_set_id == record.id, Item.category.in_(categories),
        ))) if record and categories else []
        groups = {"automatic": [], "review": []}
        blocked = set()
        free_items = [item for item in items if item.category == FREE_NOTE]
        free_count = len(free_items)
        limit = free_note_limit(scope)
        touched_notes = set()
        for claim in sorted(claims, key=lambda claim: not claim.remove):
            value = claim.value
            if claim.category == FREE_NOTE:
                note = free_note(value)
                if not claim.remove and not note:
                    continue
                key = note_key(value if claim.remove else note.title)
                matches = [
                    item for item in free_items if (existing := free_note(item.value)) and note_key(existing.title) == key
                ]
                if not claim.remove and (match := claim.note_match):
                    related = next((item for item in free_items if item.id == match.item_id
                                    and item.revision == match.revision and not item.locked), None)
                    if (related and (previous := free_note(related.value)) and match.action == "merge"
                            and match.detail and (not matches or matches == [related])):
                        matches = [related]
                        value = {"title": previous.title, "detail": match.detail}
                    elif related and not matches and match.action == "replace_at_capacity" and free_count >= limit:
                        matches = [related]
                if not claim.remove and not matches and any(
                    (existing := free_note(item.value)) and note_key(existing.detail) == note_key(note.detail)
                    for item in free_items
                ):
                    continue
            elif claim.tag:
                matches = [item for item in items if item.category in PREFERENCE_CATEGORIES and (
                    claim.tag in preference_tags(item.value, negative_default=item.category == "不喜欢的玩法")
                )]
            else:
                matches = [item for item in items if canonical_category(item.category) == claim.category]
                if not claim.remove and claim.category in PROFILE_PARTS and len(matches) > 1:
                    exact = [item for item in matches if item.category == claim.category]
                    if exact:
                        matches = exact
                    else:
                        keys = profile_parts(claim.category, value).keys()
                        matching_parts = [item for item in matches if profile_parts(item.category, item.value).keys() & keys]
                        if len(matching_parts) == 1:
                            matches = matching_parts
            if claim.remove and claim.category != FREE_NOTE and not claim.tag and claim.value:
                matches = [item for item in matches if any(claim.value in text for text in (
                    [item.value] if isinstance(item.value, str) else profile_parts(item.category, item.value).values()
                ))]
            if claim.remove_part:
                matches = [item for item in matches if claim.remove_part in profile_parts(item.category, item.value)]
            item = matches[0] if len(matches) == 1 else None
            category = item.category if item and claim.remove else claim.category
            fallback = policies.get(item.category, "manual") if item else "manual"
            mode = policies.get(claim.category, fallback) if master == "per_category" else master
            if item and not claim.remove:
                value = combine_profile_values(category, item.category, item.value, value)
            if mode not in groups or (claim.remove and not matches):
                continue
            if claim.review_only or claim.remove:
                mode = "review"
            if item and not claim.remove and (
                item.category == category and item.value == value or claim.tag and preference_tags(
                    matches[0].value, negative_default=matches[0].category == "不喜欢的玩法"
                ).get(claim.tag) == value.startswith("喜欢 ")
                and (claim.tag in excluded_preference_tags(item.value)) == (claim.tag in excluded_preference_tags(value))
            ):
                continue
            if matches and (not item or item.locked or utc(item.updated_at) > message_time or (
                claim.tag and (not claim.remove and item.category != PREFERENCE or len(preference_tags(
                    item.value, negative_default=item.category == "不喜欢的玩法",
                )) != 1)
            )):
                blocked.add(claim.category)
                continue
            if category == FREE_NOTE:
                if item and item.id in touched_notes or not item and free_count >= limit:
                    blocked.add(category)
                    continue
                if item:
                    touched_notes.add(item.id)
                free_count += int(item is None)
            remove = claim.remove
            if remove and item and canonical_category(category) in PROFILE_PARTS and (claim.remove_part or claim.value):
                parts = profile_parts(category, item.value)
                targeted = [key for key, text in parts.items() if key == claim.remove_part or (
                    not claim.remove_part and claim.value in text
                )]
                if len(targeted) != 1:
                    blocked.add(claim.category)
                    continue
                del parts[targeted[0]]
                if parts:
                    value, remove = parts, False
            operation = ChangeOperation(
                operation_id=uid(), op="remove" if remove else "replace" if item else "add", category=category,
                item_id=item.id if item else None, temporary_id=None if item else uid(),
                before=item.value if item else None, after=None if remove else value,
            )
            groups[mode].append((operation, claim.quote))
        notices = []
        if blocked:
            notices.append(PersonalUpdateNotice(target=scope, status="conflict", categories=sorted(blocked)))
        for mode, changes in groups.items():
            if not changes:
                continue
            base_revision = record.revision if record else 0
            if mode == "review":
                pending = list(db.scalars(select(Proposal).where(
                    Proposal.record_set_id == record.id, Proposal.status == "pending_review",
                ))) if record else []
                existing = {
                    (op["op"], op["category"], op.get("item_id"), encoded(op["after"]))
                    for row in pending if row.payload["base_revision"] == base_revision
                    for op in row.payload["operations"]
                }
                changes = [(op, quote) for op, quote in changes if (
                    op.op, op.category, str(op.item_id) if op.item_id else None, encoded(op.after)
                ) not in existing]
            if not changes:
                continue
            proposal = ChangeProposal(
                proposal_id=uid(), target=scope, library_entry_id=entry_id, base_revision=base_revision,
                proposal_revision=1, operations=[op for op, _ in changes],
                evidence_refs=[EvidenceRef(
                    source_id=message_id, kind="user", excerpt=quote, retrieved_at=message_time,
                    applicability="本轮玩家原话",
                ) for quote in dict.fromkeys(part for _, quote in changes for part in quote.splitlines())],
            )
            outcome = self.store_proposal(db, subject, proposal, force_review=mode == "review")
            record = self.context(db, subject, scope, entry_id)
            notices.append(PersonalUpdateNotice(
                target=scope, status=outcome.status, proposal_id=outcome.proposal_id,
                categories=list(dict.fromkeys(op.category for op, _ in changes)),
            ))
        return notices

    def owned_proposal(self, db, subject, proposal_id):
        row = db.scalar(select(Proposal).where(Proposal.id == str(proposal_id), Proposal.user_id == subject.user_id))
        if row is None:
            raise AppError(404, "NOT_FOUND", "找不到该提案")
        return row

    async def edit_proposal(self, subject, proposal_id, request):
        with self.database.session() as db:
            self.user(db, subject)
            row = self.owned_proposal(db, subject, proposal_id)
            check_revision(row.revision, request.proposal_revision)
            if row.status != "pending_review":
                raise AppError(409, "PROPOSAL_NOT_PENDING", "该提案已处理，不能继续编辑")
            proposal = ChangeProposal.model_validate({**row.payload, "operations": [op.model_dump(mode="json") for op in request.operations]})
            # Editing may change suggested values, but cannot retarget the proposal's operations.
            original = [(op["operation_id"], op["op"], op.get("item_id"), op.get("temporary_id"), op.get("before")) for op in row.payload["operations"]]
            changed = [(str(op.operation_id), op.op, str(op.item_id) if op.item_id else None, op.temporary_id, op.before) for op in proposal.operations]
            if original != changed:
                raise AppError(422, "PROPOSAL_TARGET_CHANGED", "编辑建议时不能改变修改目标或原值")
            record = db.get(RecordSet, row.record_set_id)
            conflicts = self.proposal_checks(db, record, proposal)
            row.revision += 1
            row.payload = {**proposal.model_dump(mode="json"), "proposal_revision": row.revision}
            if conflicts:
                row.status, row.conflicts = "conflict", conflicts
            db.commit()
            return self.outcome(row)

    async def review_proposal(self, subject, proposal_id, revision, decision):
        with self.database.session() as db:
            self.user(db, subject)
            row = self.owned_proposal(db, subject, proposal_id)
            if row.status in {"applied", "rejected"}:
                if (decision == "accept") == (row.status == "applied"):
                    return self.outcome(row, duplicate=True)
                raise AppError(409, "PROPOSAL_ALREADY_REVIEWED", "该提案已经处理")
            check_revision(row.revision, revision)
            if row.status != "pending_review":
                return self.outcome(row)
            row.revision += 1
            if decision == "reject":
                row.status = "rejected"
            else:
                proposal = ChangeProposal.model_validate(row.payload)
                record = db.get(RecordSet, row.record_set_id)
                conflicts = self.proposal_checks(db, record, proposal)
                if conflicts:
                    row.status, row.conflicts = "conflict", conflicts
                elif "manual" in self.proposal_modes(db, subject, proposal):
                    row.status = "manual_required"
                else:
                    self.apply_proposal(db, record, row, proposal)
            db.commit()
            return self.outcome(row)

    def offset(self, cursor):
        try:
            value = int(cursor or "0")
            if value < 0 or value > 1000000:
                raise ValueError()
            return value
        except ValueError as error:
            raise AppError(422, "INVALID_CURSOR", "分页标识无效，请刷新后重试") from error

    async def list_proposals(self, subject, cursor=None):
        with self.database.session() as db:
            self.user(db, subject)
            offset = self.offset(cursor)
            rows = list(db.scalars(select(Proposal).where(Proposal.user_id == subject.user_id)
                                  .order_by(Proposal.created_at.desc(), Proposal.id).offset(offset).limit(101)))
            return ProposalPage(items=[PersonalProposal(**{**row.payload, "proposal_revision": row.revision}, status=row.status)
                                       for row in rows[:100]], next_cursor=str(offset + 100) if len(rows) > 100 else None)

    async def list_changes(self, subject, cursor=None):
        with self.database.session() as db:
            self.user(db, subject)
            offset = self.offset(cursor)
            rows = db.execute(select(Change, RecordSet).join(RecordSet).where(RecordSet.user_id == subject.user_id)
                              .order_by(Change.created_at.desc(), Change.id).offset(offset).limit(101)).all()
            return ChangePage(items=[PersonalChange(change_id=change.id, target="game" if record.library_entry_id else "global",
                library_entry_id=record.library_entry_id, revision=record.revision, label=change.label,
                undone=change.undone, created_at=change.created_at) for change, record in rows[:100]],
                next_cursor=str(offset + 100) if len(rows) > 100 else None)

    async def undo_change(self, subject, change_id, body):
        with self.database.session() as db:
            self.user(db, subject)
            body = {"change_id": str(change_id), **body}
            cached = self.cached(db, subject, body)
            if cached:
                return cached
            row = db.execute(select(Change, RecordSet).join(RecordSet).where(
                Change.id == str(change_id), RecordSet.user_id == subject.user_id)).first()
            if not row:
                raise AppError(404, "NOT_FOUND", "找不到该修改记录")
            change, record = row
            target = self.context(db, subject, body["scope"], body.get("library_entry_id"))
            if target is None or target.id != record.id:
                raise AppError(404, "NOT_FOUND", "修改记录不属于指定游戏或画像")
            if change.undone:
                return PersonalEditResult(status="duplicate", revision=record.revision, change_id=change.id)
            check_revision(record.revision, body["expected_revision"])
            for after in change.after:
                if not matches_snapshot(db.get(Item, after["id"]), after["item"]):
                    raise AppError(409, "UNDO_CONFLICT", "该条目已有后续变化，不能覆盖；请手动核对并修改")
            check_free_capacity(db, record, sum(
                entry["item"] is not None and entry["item"]["category"] == FREE_NOTE for entry in change.before
            ) - sum(entry["item"] is not None and entry["item"]["category"] == FREE_NOTE for entry in change.after))
            record.revision += 1
            for before in change.before:
                item = db.get(Item, before["id"])
                previous = before["item"]
                if previous is None:
                    if item is not None:
                        db.delete(item)
                else:
                    if item is None:
                        item = Item(id=before["id"], record_set_id=record.id)
                        db.add(item)
                    item.category, item.value, item.locked = previous["category"], previous["value"], previous["locked"]
                    item.sources, item.revision, item.updated_at = previous["sources"], record.revision, now()
            change.undone = True
            result = PersonalEditResult(revision=record.revision, change_id=change.id)
            self.remember(db, subject, record, body, result)
            db.commit()
            return result

    async def export_user_data(self, subject, operation_id):
        with self.database.session() as db:
            self.user(db, subject)
            records = list(db.scalars(select(RecordSet).where(RecordSet.user_id == subject.user_id)))
            ids = [record.id for record in records]
            def rows(model, statement):
                return [{column.name: getattr(row, column.name) for column in model.__table__.columns}
                        for row in db.scalars(statement)]
            from fastapi.encoders import jsonable_encoder
            return jsonable_encoder({
                "records": [{"record_set_id": record.id, "scope": "game" if record.library_entry_id else "global", "library_entry_id": record.library_entry_id,
                             "revision": record.revision, "items": [item_payload(record, item) for item in db.scalars(
                                 select(Item).where(Item.record_set_id == record.id))]} for record in records],
                "changes": rows(Change, select(Change).where(Change.record_set_id.in_(ids))),
                "policies": rows(Policy, select(Policy).where(Policy.user_id == subject.user_id)),
                "proposals": rows(Proposal, select(Proposal).where(Proposal.user_id == subject.user_id)),
            })

    async def delete_user_data(self, subject, operation_id):
        with self.database.session() as db:
            db.execute(delete(RecordSet).where(RecordSet.user_id == subject.user_id))
            db.execute(delete(Policy).where(Policy.user_id == subject.user_id))
            db.commit()

    async def delete_game_record(self, subject, entry_id, operation_id):
        # Library deletion uses its transaction's FK cascade for the built-in provider.
        with self.database.session() as db:
            db.execute(delete(RecordSet).where(RecordSet.user_id == subject.user_id, RecordSet.library_entry_id == entry_id))
            db.commit()

    async def rebind_game_record(self, subject, source_id, target_id, revision):
        # Identity resolution keeps the entry UUID stable; moving to another entry requires review.
        if source_id != target_id:
            raise AppError(409, "RECORD_MERGE_REQUIRES_REVIEW", "合并不同游戏条目的个人记录需要单独审核")
