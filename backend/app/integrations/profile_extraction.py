"""Independent semantic extraction shared by the workflow and tool providers."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from pydantic import ValidationError

from ..core import AppError
from ..personal_claims import (
    MatchedNote,
    NoteMatch,
    ProfileObservation,
    free_note,
    free_note_limit,
    reviewed_claims,
)
from ..profile_fields import ENVIRONMENT, FREE_NOTE
from .agent_grounding import EXTRACT_PROFILE, MATCH_FREE_NOTE
from .contracts import ExecutionContext

logger = logging.getLogger(__name__)
# One narrowly scoped compatibility alias. Never accept server-side record references from the model.
ENV_KEYS = {"难度": "difficulty", "模式": "mode", "版本": "version", "模组": "mods"}


def parse_observations(output: dict) -> list[dict]:
    raw = output.get("profile_observations", output.get("observations"))
    if not isinstance(raw, list):
        logger.info("Invalid profile extraction envelope")
        return []
    observations = []
    for item in raw[:6]:
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        if item.get("category") == FREE_NOTE and isinstance(value, dict):
            # Some JSON models nest the title. Accept only an unambiguous scalar pair.
            if (
                item.get("intent", "upsert") != "upsert"
                or "title" in item
                or value.keys() not in ({"title", "value"}, {"title", "detail"})
            ):
                continue
            detail = value.get("detail", value.get("value"))
            if not isinstance(detail, str):
                continue
            item = {**item, "title": value["title"], "value": detail}
        if item.get("category") == ENVIRONMENT and isinstance(value, dict):
            normalized = {ENV_KEYS.get(k, k): v for k, v in value.items()}
            if len(normalized) != len(value):
                continue
            item = {**item, "value": normalized}
        try:
            observation = ProfileObservation.model_validate(item)
        except ValidationError:
            logger.info("Invalid profile observation")
            continue
        observations.append(observation.model_dump(exclude_unset=True))
    return observations


@dataclass
class ProfileExtractor:
    grounding: object
    kind: str
    match_notes: bool = True

    async def run(self, context: ExecutionContext, question: str) -> list[dict]:
        try:
            async with asyncio.timeout(6):
                return await self.extract_profile(context, question)
        except Exception as error:  # noqa: BLE001 - isolate the optional provider
            # This optional branch must never invalidate an otherwise usable answer.
            logger.warning("Profile extraction failed (%s)", type(error).__name__)
            return []

    async def extract_profile(self, context: ExecutionContext, question: str) -> list[dict]:
        try:
            output = await self.grounding.json(
                EXTRACT_PROFILE,
                {"kind": self.kind, "latest_user_message": question},
                max_tokens=650,
            )
        except AppError as error:
            logger.info("Profile extraction unavailable (%s)", error.code)
            return []
        observations = parse_observations(output)
        if not self.match_notes:
            return [item for item in observations if item["category"] != FREE_NOTE]
        notes = [
            claim
            for claim in reviewed_claims(question, self.kind, observations)
            if claim.category == FREE_NOTE and not claim.remove
        ]
        if not notes:
            return observations
        try:
            scope = "game" if self.kind == "guide" else "global"
            entry = (
                await context.tools.get_game_info(context.game_ref)
                if scope == "game" and context.game_ref
                else {}
            )
            entry_id = entry.get("id")
            if scope == "game" and not entry_id:
                return observations
            result = await context.tools.query_personal_context(scope, entry_id, [FREE_NOTE])
            limit = free_note_limit(scope)
            rows = [(item, note) for item in result.items[-limit:] if (note := free_note(item.value))]
            if not rows:
                return observations
            existing = [
                {"candidate": index, "locked": item.locked, **note.model_dump()}
                for index, (item, note) in enumerate(rows, 1)
            ]
            # One additional model round, only for verified free-note intents with history.
            response = await self.grounding.json(
                MATCH_FREE_NOTE,
                {
                    "new_notes": [
                        {"note": index, **claim.value, "quote": claim.quote}
                        for index, claim in enumerate(notes, 1)
                    ],
                    "existing": existing,
                    "at_capacity": len(result.items) >= limit,
                },
                max_tokens=700,
            )
            matches = response.get("matches")
            if not isinstance(matches, list):
                return observations
            for raw_match in matches[: len(notes)]:
                try:
                    match = NoteMatch.model_validate(raw_match)
                except ValidationError:
                    continue
                if match.note > len(notes) or match.candidate > len(rows):
                    continue
                claim, (item, _) = notes[match.note - 1], rows[match.candidate - 1]
                if item.locked:
                    continue
                for observation in observations:
                    if (
                        observation.get("title") == claim.value["title"]
                        and observation.get("quote", "").startswith(claim.quote)
                        and observation.get("intent", "upsert") == "upsert"
                    ):
                        observation.setdefault(
                            "note_match",
                            MatchedNote(
                                item_id=str(item.item_id),
                                revision=item.revision,
                                action=match.action,
                                detail=match.detail.strip(),
                            ).model_dump(),
                        )
        except AppError:
            pass
        return observations
