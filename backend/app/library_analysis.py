from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .core import AppError, now
from .integrations.recommendation_clients import fetch_steam_estimate
from .models import (
    GameFact,
    GameRef,
    LibraryAnalysis,
    LibraryEntry,
    PlatformSnapshot,
    SteamGameMetadata,
    SteamPlaytimeEstimate,
    User,
)
from .security import utc

TAG_ALIASES = {
    "exploration": "探索",
    "open world": "开放世界",
    "action": "动作",
    "rpg": "角色扮演",
    "adventure": "冒险",
    "strategy": "策略",
    "card game": "卡牌",
    "deckbuilding": "卡牌",
    "puzzle": "解谜",
    "co-op": "合作",
    "online co-op": "合作",
    "singleplayer": "单人",
    "multiplayer": "多人",
    "relaxing": "放松",
    "casual": "休闲",
    "sandbox": "沙盒",
    "survival": "生存",
    "building": "建造",
    "simulation": "模拟",
    "roguelike": "肉鸽",
    "roguelite": "肉鸽",
    "story rich": "剧情",
    "platformer": "平台",
    "2d platformer": "平台",
    "farming sim": "种田",
    "farming": "种田",
}


def tags_from(value) -> list[str]:
    words = (
        re.split(r"[/,，、;；|\n]+", value)
        if isinstance(value, str)
        else value
        if isinstance(value, list)
        else []
    )
    return list(
        dict.fromkeys(
            TAG_ALIASES.get(word.strip().casefold(), word.strip().casefold()[:64])
            for word in words
            if isinstance(word, str) and word.strip()
        )
    )


@dataclass
class LibraryGame:
    entry_id: str
    game_ref: str
    title: str
    app_id: int | None
    public_title: str | None
    minutes: int | None
    tags: list[str]
    estimate: dict
    store_description: dict | None = None


class AnalysisState(TypedDict, total=False):
    user_id: str
    games: list[LibraryGame]
    result: dict | None


def steam_app_id(identity: GameRef) -> int | None:
    if (
        identity.platform == "steam"
        and identity.identity_status == "resolved"
        and identity.external_id
        and re.fullmatch(r"[0-9]{1,10}", identity.external_id)
    ):
        return int(identity.external_id)
    return None


def read_library_games(db, user_id: str, *, candidates_only: bool = False) -> list[LibraryGame]:
    statement = (
        select(LibraryEntry, GameRef, PlatformSnapshot.name, PlatformSnapshot.playtime_minutes)
        .join(GameRef, LibraryEntry.game_ref == GameRef.id)
        .outerjoin(PlatformSnapshot, PlatformSnapshot.entry_id == LibraryEntry.id)
        .where(LibraryEntry.user_id == user_id)
        .order_by(LibraryEntry.id)
    )
    if candidates_only:
        statement = statement.where(
            LibraryEntry.ownership == "owned",
            LibraryEntry.hidden.is_(False),
            LibraryEntry.archived.is_(False),
            GameRef.identity_status == "resolved",
        )
    games = []
    cursor = ""
    while True:
        page = db.execute(statement.where(LibraryEntry.id > cursor).limit(100)).all()
        if not page:
            return games
        cursor = page[-1][0].id
        facts: dict[str, dict] = defaultdict(dict)
        for fact in db.scalars(
            select(GameFact)
            .where(
                GameFact.entry_id.in_([record[0].id for record in page]),
                GameFact.fact_type.in_(("tags", "user_tags", "user_playtime_minutes")),
                GameFact.availability == "available",
            )
            .order_by(GameFact.fetched_at, GameFact.id)
        ):
            facts[fact.entry_id][fact.fact_type] = fact.value
        app_ids = [steam_app_id(identity) for _, identity, _, _ in page]
        estimates = {
            row.app_id: row.data
            for row in db.scalars(
                select(SteamPlaytimeEstimate).where(
                    SteamPlaytimeEstimate.app_id.in_([app_id for app_id in app_ids if app_id is not None])
                )
            )
        }
        store_data = {
            row.app_id: row.data for row in db.scalars(
                select(SteamGameMetadata).where(SteamGameMetadata.app_id.in_(app_id for app_id in app_ids if app_id))
            )
        }
        for (entry, identity, public_title, minutes), app_id in zip(page, app_ids, strict=True):
            fact = facts[entry.id]
            manual_minutes = fact.get("user_playtime_minutes")
            if minutes is None and type(manual_minutes) is int and manual_minutes >= 0:
                minutes = manual_minutes
            metadata = store_data.get(app_id, {})
            tags = list(dict.fromkeys(
                tags_from(fact.get("user_tags")) + tags_from(fact.get("tags"))
                + tags_from((metadata.get("tags") or {}).get("value")) + tags_from(metadata.get("genres"))
            ))
            estimate = estimates.get(app_id, {})
            description = metadata.get("description") or {}
            games.append(
                LibraryGame(
                    entry.id,
                    identity.id,
                    entry.display_name,
                    app_id,
                    public_title or metadata.get("name") or estimate.get("name"),
                    minutes,
                    tags,
                    estimate,
                    description if description.get("source") == "steam_store" else None,
                )
            )


def analyse_games(games: list[LibraryGame]) -> dict:
    signals: dict[str, list[tuple[float, str]]] = defaultdict(list)
    details = []
    for game in games:
        tags = list(dict.fromkeys(game.tags + tags_from(game.estimate.get("tags"))))[:12]
        median = game.estimate.get("median_forever")
        average = game.estimate.get("average_forever")
        baseline = median or average
        ratio = round(game.minutes / baseline, 2) if game.minutes is not None and baseline else None
        state = "missing_time" if game.minutes is None else "unplayed" if game.minutes == 0 else "played"
        if state == "played":
            # A below-baseline game provides weaker positive evidence, rather than a negative label.
            score = (
                min(2.0, math.log1p(ratio))
                if ratio is not None
                else min(0.45, math.log1p(game.minutes / 60) / 5)
            )
            for tag in tags:
                signals[tag].append((score, game.title))
        details.append(
            {
                "entry_id": game.entry_id,
                "title": game.title,
                "status": state,
                "minutes": game.minutes,
                "median_minutes": median,
                "average_minutes": average,
                "ratio": ratio,
                "tags": tags,
                "source_url": game.estimate.get("url"),
                "source_date": game.estimate.get("fetched_at"),
            }
        )
    preferences = []
    for tag, evidence in signals.items():
        # Limit any single title's influence and surface how many titles informed each preference.
        strongest = sorted(evidence, reverse=True)[:5]
        preferences.append(
            {
                "tag": tag,
                "weight": round(sum(score for score, _ in strongest), 3),
                "sample_count": len(evidence),
                "examples": [title for _, title in strongest[:3]],
            }
        )
    preferences.sort(key=lambda item: (-item["weight"], -item["sample_count"], item["tag"]))
    comparisons = sorted(
        (item for item in details if item["ratio"] is not None and item["status"] == "played"),
        key=lambda item: (-item["ratio"], item["title"]),
    )[:3]
    return {
        "total": len(details),
        "played": sum(item["status"] == "played" for item in details),
        "with_baseline": sum(item["ratio"] is not None for item in details),
        "preferences": preferences[:20],
        "comparisons": comparisons,
        "games": details,
    }


def mark_library_changed(db, user_id: str, *, removed_game: bool = False):
    fields = {"dirty": True}
    if removed_game:
        fields.update(result=None, updated_at=None)
    db.execute(update(LibraryAnalysis).where(LibraryAnalysis.user_id == user_id).values(**fields))


class LibraryAnalysisService:
    def __init__(self, db, runtime, settings):
        self.db, self.runtime = db, runtime
        self.max_age = timedelta(days=max(1, settings.library_analysis_refresh_days))
        self.interval = settings.maintenance_interval_seconds
        self.active: set[str] = set()
        self.stats_lock = asyncio.Lock()
        self.next_stats_request = 0.0
        self.stats_retry_at = 0.0
        self.fetch_estimate = fetch_steam_estimate
        graph = StateGraph(AnalysisState)
        graph.add_node("read", self.read_games)
        graph.add_node("enrich", self.enrich_games)
        graph.add_node("summarize", self.summarize)
        graph.add_edge(START, "read")
        graph.add_edge("read", "enrich")
        graph.add_conditional_edges("enrich", lambda state: END if "result" in state else "summarize")
        graph.add_edge("summarize", END)
        self.graph = graph.compile()

    def recover(self):
        with self.db.session() as db:
            db.execute(
                update(LibraryAnalysis).where(LibraryAnalysis.status == "running").values(status="queued")
            )
            db.commit()

    def view(self, user_id: str) -> dict:
        with self.db.session() as db:
            row = db.get(LibraryAnalysis, user_id)
            return self.payload(row)

    def payload(self, row: LibraryAnalysis | None) -> dict:
        if not row:
            return {"status": "empty", "stale": False, "updated_at": None, "result": None}
        stale = bool(row.dirty or row.updated_at and utc(row.updated_at) <= now() - self.max_age)
        return {"status": row.status, "stale": stale, "updated_at": row.updated_at, "result": row.result}

    def request(self, user_id: str, *, force: bool = False, summary: bool = False) -> dict:
        with self.db.session() as db:
            user = db.scalar(select(User).where(User.id == user_id).with_for_update())
            if not user or user.status != "active" or not user.ai_context_consent:
                raise AppError(403, "AI_CONSENT_REQUIRED", "请先同意 AI 上下文授权")
            row = db.get(LibraryAnalysis, user_id)
            if row is None:
                row = LibraryAnalysis(user_id=user_id, status="queued")
                db.add(row)
            elif row.status not in {"queued", "running"} and self.refresh_due(row, force=force):
                row.status = "queued"
            db.commit()
            payload = self.payload(row)
        if payload["status"] == "queued":
            self.launch(user_id)
        if summary and payload["result"] is not None:
            payload["result"] = {key: value for key, value in payload["result"].items() if key != "games"}
        return payload

    def refresh_due(self, row: LibraryAnalysis, *, force: bool = False) -> bool:
        if force:
            return True
        if (
            row.status == "failed"
            and row.finished_at
            and utc(row.finished_at) > now() - timedelta(minutes=15)
        ):
            return False
        return row.updated_at is None or self.payload(row)["stale"]

    def launch(self, user_id: str) -> None:
        if user_id not in self.active and len(self.active) < 2:
            self.active.add(user_id)
            self.runtime.spawn(self.run(user_id))

    async def maintain(self):
        while True:
            try:
                with self.db.session() as db:
                    due = db.execute(
                        select(LibraryAnalysis.user_id, LibraryAnalysis.status)
                        .join(User, User.id == LibraryAnalysis.user_id)
                        .where(
                            User.status == "active",
                            User.ai_context_consent.is_(True),
                            LibraryAnalysis.status != "running",
                            or_(
                                LibraryAnalysis.status == "queued",
                                LibraryAnalysis.dirty.is_(True),
                                LibraryAnalysis.updated_at.is_(None),
                                LibraryAnalysis.updated_at <= now() - self.max_age,
                            ),
                        )
                        .order_by(LibraryAnalysis.finished_at.asc().nulls_first())
                    ).all()
                for user_id, status in due:
                    if len(self.active) >= 2:
                        break
                    if status == "queued":
                        self.launch(user_id)
                    else:
                        self.request(user_id, summary=True)
            except (SQLAlchemyError, AppError):
                # A transient database error is retried on the next maintenance tick.
                logging.getLogger(__name__).warning("Library analysis maintenance failed")
            await asyncio.sleep(max(1, self.interval))

    def may_analyse(self, user_id: str) -> bool:
        with self.db.session() as db:
            user = db.get(User, user_id)
            return bool(user and user.status == "active" and user.ai_context_consent)

    async def run(self, user_id: str):
        try:
            with self.db.session() as db:
                row = db.scalar(
                    select(LibraryAnalysis).where(LibraryAnalysis.user_id == user_id).with_for_update()
                )
                if not row or row.status != "queued" or not self.may_analyse(user_id):
                    return
                row.status, row.dirty = "running", False
                db.commit()
            with tracing_context(enabled=False):
                output = await self.graph.ainvoke({"user_id": user_id})
            self.finish(user_id, output.get("result"))
        except Exception:  # noqa: BLE001 - a failed graph node must release the background job
            logging.getLogger(__name__).warning("Library analysis job failed")
            self.finish(user_id)
        finally:
            self.active.discard(user_id)

    async def read_games(self, state: AnalysisState):
        with self.db.session() as db:
            return {"games": read_library_games(db, state["user_id"])}

    async def enrich_games(self, state: AnalysisState):
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            for game in state["games"]:
                if not self.may_analyse(state["user_id"]):
                    return {"result": None}
                if game.app_id:
                    game.estimate = await self.estimate(client, game.app_id)
        return {"games": state["games"]}

    async def summarize(self, state: AnalysisState):
        return {"result": analyse_games(state["games"])}

    def finish(self, user_id: str, result: dict | None = None):
        with self.db.session() as db:
            user = db.scalar(select(User).where(User.id == user_id).with_for_update())
            row = db.scalar(
                select(LibraryAnalysis).where(LibraryAnalysis.user_id == user_id).with_for_update()
            )
            if not row or row.status != "running":
                return
            row.finished_at = now()
            if (
                result is not None
                and row.dirty
                and user
                and user.status == "active"
                and user.ai_context_consent
            ):
                row.status = "queued"
            elif result is not None and user and user.status == "active" and user.ai_context_consent:
                row.updated_at, row.status, row.result = row.finished_at, "ready", result
            else:
                row.status, row.dirty = "failed", True
            db.commit()

    async def estimate(self, client: httpx.AsyncClient, app_id: int) -> dict:
        async with self.stats_lock:
            with self.db.session() as db:
                row = db.get(SteamPlaytimeEstimate, app_id)
                prior = row.data if row else {}
                lifetime = self.max_age if prior.get("url") else timedelta(hours=1)
                if row and utc(row.fetched_at) > now() - lifetime:
                    return prior
            loop = asyncio.get_running_loop()
            if loop.time() < self.stats_retry_at:
                return prior
            await asyncio.sleep(max(0, self.next_stats_request - loop.time()))
            self.next_stats_request = loop.time() + 1.0
            try:
                data = await self.fetch_estimate(client, app_id)
            except (httpx.HTTPError, ValueError):
                self.stats_retry_at = loop.time() + 60
                return prior
            timestamp = now()
            if data:
                data["fetched_at"] = timestamp.isoformat()
            data = data or prior
            with self.db.session() as db:
                db.merge(SteamPlaytimeEstimate(app_id=app_id, data=data, fetched_at=timestamp))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
            return data
