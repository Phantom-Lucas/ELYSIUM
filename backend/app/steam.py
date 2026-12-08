from __future__ import annotations

import asyncio
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .core import AppError, now
from .models import GameRef, ImportJob, LibraryEntry, PlatformSnapshot, SteamLink, User
from .steam_credentials import effective_steam_key

OP = "https://steamcommunity.com/openid/login"
OP_ENDPOINTS = {OP, "https://steamcommunity.com/openid/"}
OPENID_NS = "http://specs.openid.net/auth/2.0"


class SteamGame(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    appid: int = Field(gt=0, le=4294967295)
    name: str = Field(min_length=1, max_length=200)
    playtime_forever: int = Field(ge=0)
    img_icon_url: str = ""


def parse_owned_games(payload: dict) -> list[SteamGame]:
    response = payload.get("response")
    if not isinstance(response, dict) or type(response.get("game_count")) is not int:
        raise AppError(
            503, "STEAM_DATA_UNAVAILABLE", "游戏资料不可见或响应不完整，请检查隐私设置", retryable=True
        )
    count = response["game_count"]
    games = response.get("games", [] if count == 0 else None)
    if not isinstance(games, list) or count < 0 or len(games) != count:
        raise AppError(
            503, "STEAM_PARTIAL_RESPONSE", "Steam 返回的数据不完整，原游戏库已保留", retryable=True
        )
    try:
        parsed = [SteamGame.model_validate(game) for game in games]
        if len({g.appid for g in parsed}) != count:
            raise ValueError("Duplicate AppID")
        return parsed
    except (ValidationError, ValueError) as error:
        raise AppError(
            503, "STEAM_PARTIAL_RESPONSE", "Steam 数据格式异常，原游戏库已保留", retryable=True
        ) from error


class DiscoveryLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.provider = None
        self.local_id = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "openid2.provider":
            self.provider = values.get("href")
        if tag == "link" and values.get("rel") == "openid2.local_id":
            self.local_id = values.get("href")


class RealSteam:
    def __init__(self, settings, transport=None):
        self.settings, self.transport = settings, transport

    def client(self):
        return httpx.AsyncClient(
            timeout=self.settings.steam_http_timeout_seconds, transport=self.transport, follow_redirects=False
        )

    async def fetch_games(self, steam_id: str, scenario: str = "public", *, api_key: str | None = None) -> list[SteamGame]:
        key = self.settings.steam_web_api_key if api_key is None else api_key
        if not key:
            raise AppError(503, "STEAM_NOT_CONFIGURED", "请先在导入页填写并保存 Steam Web API Key。")
        params = {
            "format": "json",
            "input_json": __import__("json").dumps(
                {"steamid": steam_id, "include_appinfo": True, "include_played_free_games": True}
            ),
        }
        async with self.client() as client:
            for attempt in range(2):
                try:
                    response = await client.get(
                        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/", params=params,
                        headers={"x-webapi-key": key},
                    )
                    if (response.status_code == 429 or response.status_code >= 500) and attempt == 0:
                        await asyncio.sleep(0.5)
                        continue
                    response.raise_for_status()
                    return parse_owned_games(response.json())
                except (httpx.TimeoutException, httpx.NetworkError) as error:
                    if attempt == 0:
                        continue
                    raise AppError(
                        503, "STEAM_TIMEOUT", "Steam 连接超时，原游戏库已保留", retryable=True
                    ) from error
                except (httpx.HTTPStatusError, ValueError) as error:
                    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {401, 403}:
                        raise AppError(503, "STEAM_KEY_REJECTED", "Steam 拒绝了 API Key，请在导入页检查或重新填写。") from error
                    raise AppError(
                        503, "STEAM_UPSTREAM_ERROR", "Steam 暂不可用，原游戏库已保留", retryable=True
                    ) from error
        raise AppError(503, "STEAM_UPSTREAM_ERROR", "Steam 暂不可用", retryable=True)

    async def _discovery(self, client, claimed_id: str, endpoint: str) -> None:
        # Only Steam's identifier namespace is accepted; discovery cannot become an arbitrary URL fetch.
        url = claimed_id.replace("http://", "https://", 1)
        for _ in range(5):
            parts = urlsplit(url)
            if (
                parts.scheme != "https"
                or parts.hostname != "steamcommunity.com"
                or parts.port not in (None, 443)
            ):
                raise AppError(400, "STEAM_DISCOVERY_INVALID", "Steam 身份发现地址不正确")
            response = await client.get(url, headers={"Accept": "application/xrds+xml, text/html"})
            if response.is_redirect:
                from urllib.parse import urljoin

                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            location = response.headers.get("x-xrds-location")
            if location and location != url:
                url = location
                continue
            if len(response.content) > 1_000_000:
                raise AppError(400, "STEAM_DISCOVERY_INVALID", "Steam 身份描述过大")
            try:
                root = ElementTree.fromstring(response.content)
                services = root.findall(".//{*}Service")
                if any(
                    endpoint in [node.text for node in service.findall("{*}URI")]
                    and "http://specs.openid.net/auth/2.0/signon"
                    in [node.text for node in service.findall("{*}Type")]
                    for service in services
                ):
                    return
            except ElementTree.ParseError:
                pass
            links = DiscoveryLinks()
            links.feed(response.text)
            if links.provider == endpoint and (not links.local_id or links.local_id == claimed_id):
                return
            break
        raise AppError(400, "STEAM_DISCOVERY_INVALID", "无法验证 Steam 身份描述，请重试")

    async def verify_assertion(self, pairs: list[tuple[str, str]], return_to: str) -> tuple[str, str]:
        params = dict(pairs)
        if len(pairs) != len(params):
            raise AppError(400, "STEAM_ASSERTION_INVALID", "回调包含重复参数")
        claimed = params.get("openid.claimed_id", "")
        endpoint = params.get("openid.op_endpoint", "")
        required_signed = {
            "op_endpoint",
            "claimed_id",
            "identity",
            "return_to",
            "response_nonce",
            "assoc_handle",
        }
        nonce = params.get("openid.response_nonce", "")
        if (
            params.get("openid.mode") != "id_res"
            or params.get("openid.ns") != OPENID_NS
            or endpoint not in OP_ENDPOINTS
            or params.get("openid.return_to") != return_to
            or params.get("openid.identity") != claimed
            or not re.fullmatch(r"https?://steamcommunity\.com/openid/id/\d{17}", claimed)
            or not required_signed.issubset(set(params.get("openid.signed", "").split(",")))
        ):
            raise AppError(400, "STEAM_ASSERTION_INVALID", "Steam 身份回调验证失败")
        try:
            from datetime import datetime

            timestamp = datetime.fromisoformat(nonce[:20].replace("Z", "+00:00"))
            if abs((now() - timestamp).total_seconds()) > 300 or len(nonce) <= 20:
                raise ValueError("Expired nonce")
        except (ValueError, TypeError) as error:
            raise AppError(400, "STEAM_NONCE_INVALID", "Steam 回调已过期") from error
        try:
            async with self.client() as client:
                await self._discovery(client, claimed, endpoint)
                check = {key: value for key, value in pairs if key.startswith("openid.")}
                check["openid.mode"] = "check_authentication"
                response = await client.post(OP, data=check)
                response.raise_for_status()
                fields = dict(line.split(":", 1) for line in response.text.splitlines() if ":" in line)
                if fields.get("is_valid") != "true" or fields.get("ns") != OPENID_NS:
                    raise AppError(400, "STEAM_SIGNATURE_INVALID", "Steam 签名验证失败")
        except (httpx.HTTPError, ElementTree.ParseError) as error:
            raise AppError(
                503, "STEAM_AUTH_UNAVAILABLE", "Steam 身份验证服务暂不可用", retryable=True
            ) from error
        return claimed.rsplit("/", 1)[1], nonce


DEMO_REFERENCE_GAMES = json.loads(Path(__file__).with_name("demo_games.json").read_text(encoding="utf-8"))
DEMO_GAMES = [
    (value["app_id"], value["name"], round((value["hours"] or 0) * 60))
    for value in DEMO_REFERENCE_GAMES
    if value["owned"]
]


class DemoSteam:
    async def fetch_games(self, steam_id: str, scenario: str = "public") -> list[SteamGame]:
        await asyncio.sleep(0.05)
        if scenario == "empty":
            return []
        if scenario == "private":
            return parse_owned_games({"response": {}})
        if scenario == "partial":
            return parse_owned_games({"response": {"game_count": 2, "games": []}})
        if scenario == "timeout":
            raise AppError(503, "STEAM_TIMEOUT", "示例：Steam 连接超时，原游戏库已保留", retryable=True)
        return [
            SteamGame(appid=app_id, name=name, playtime_forever=minutes)
            for app_id, name, minutes in [*DEMO_GAMES, (1203620, "雾锁王国", 0)]
        ]


def game_reference(db: Session, app_id: int) -> GameRef:
    game = db.scalar(select(GameRef).where(GameRef.platform == "steam", GameRef.external_id == str(app_id)))
    if game is None:
        # Savepoint isolates a concurrent insertion of the same global platform identity.
        from sqlalchemy.exc import IntegrityError

        try:
            with db.begin_nested():
                game = GameRef(platform="steam", external_id=str(app_id), identity_status="resolved")
                db.add(game)
                db.flush()
        except IntegrityError:
            game = db.scalar(
                select(GameRef).where(GameRef.platform == "steam", GameRef.external_id == str(app_id))
            )
    return game


def merge_import(db: Session, job_id: str, games: list[SteamGame], *, fetch_metadata=False) -> dict:
    preliminary = db.get(ImportJob, job_id)
    if preliminary is None:
        return {}
    # Consistent lock order with disconnect/account deletion: user, job, link.
    user = db.scalar(select(User).where(User.id == preliminary.user_id).with_for_update())
    job = db.scalar(
        select(ImportJob)
        .where(ImportJob.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None or job.status not in {"queued", "running"}:
        return {}
    link = db.scalar(select(SteamLink).where(SteamLink.user_id == job.user_id).with_for_update())
    if not user or user.status != "active" or not link or link.revision != job.link_revision:
        job.status, job.error_code, job.finished_at = "cancelled", "STEAM_LINK_CHANGED", now()
        db.commit()
        return {}
    counts = {"added": 0, "updated": 0, "unchanged": 0, "unresolved": 0, "received": len(games)}
    for game in games:
        reference = game_reference(db, game.appid)
        entry = db.scalar(
            select(LibraryEntry)
            .where(LibraryEntry.user_id == job.user_id, LibraryEntry.game_ref == reference.id)
            .with_for_update()
        )
        created = entry is None
        if created:
            entry = LibraryEntry(user_id=job.user_id, game_ref=reference.id, display_name=game.name)
            db.add(entry)
            db.flush()
        snapshot = db.get(PlatformSnapshot, entry.id)
        changed = (
            entry.ownership != "owned"
            or snapshot is None
            or (
                snapshot.name,
                snapshot.playtime_minutes,
                snapshot.source_steam_id,
            )
            != (game.name, game.playtime_forever, job.steam_id)
        )
        if snapshot is None:
            snapshot = PlatformSnapshot(entry_id=entry.id)
            db.add(snapshot)
        snapshot.source_steam_id, snapshot.app_id, snapshot.name = job.steam_id, game.appid, game.name
        snapshot.playtime_minutes, snapshot.import_job_id, snapshot.fetched_at = (
            game.playtime_forever,
            job.id,
            now(),
        )
        snapshot.image_ref = (
            (
                f"https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/"
                f"{game.appid}/{game.img_icon_url}.jpg"
            )
            if re.fullmatch(r"[0-9a-f]{40}", game.img_icon_url)
            else None
        )
        if not entry.name_overridden:
            entry.display_name = game.name
        entry.ownership = "owned"
        if changed and not created:
            entry.revision += 1
        counts["added" if created else "updated" if changed else "unchanged"] += 1
    counts["unresolved"] = (
        db.query(LibraryEntry)
        .join(GameRef, LibraryEntry.game_ref == GameRef.id)
        .filter(LibraryEntry.user_id == job.user_id, GameRef.identity_status == "unmatched")
        .count()
    )
    link.last_success_at = now()
    job.status, job.counts, job.finished_at = "succeeded", counts, now()
    if counts["added"] or counts["updated"]:
        from .library_analysis import mark_library_changed

        mark_library_changed(db, user.id)
    if fetch_metadata and not user.is_demo:
        from .game_metadata import queue_metadata

        queue_metadata(db, [game.appid for game in games])
    db.commit()
    return counts


async def run_import(app, job_id: str, scenario: str, selected_games: list[SteamGame] | None = None):
    try:
        with app.state.db.session() as db:
            preliminary = db.get(ImportJob, job_id)
            if not preliminary:
                return
            user = db.scalar(select(User).where(User.id == preliminary.user_id).with_for_update())
            job = db.scalar(select(ImportJob).where(ImportJob.id == job_id).with_for_update().execution_options(populate_existing=True))
            if not user or user.status != "active" or not job or job.status != "queued":
                return
            adapter = app.state.demo_steam if user.is_demo else app.state.steam
            api_key = effective_steam_key(db, app.state.settings, user.id) if isinstance(adapter, RealSteam) else None
            job.status = "running"
            steam_id = job.steam_id
            db.commit()
        games = selected_games if selected_games is not None else await asyncio.wait_for(
            adapter.fetch_games(steam_id, scenario, api_key=api_key)
            if isinstance(adapter, RealSteam) else adapter.fetch_games(steam_id, scenario),
            timeout=app.state.settings.steam_import_deadline_seconds,
        )
        with app.state.db.session() as db:
            imported = merge_import(db, job_id, games, fetch_metadata=isinstance(adapter, RealSteam))
        if imported and isinstance(adapter, RealSteam):
            app.state.game_metadata.wake.set()
    except Exception as error:
        code = (
            error.code
            if isinstance(error, AppError)
            else "STEAM_TIMEOUT"
            if isinstance(error, TimeoutError)
            else "STEAM_IMPORT_FAILED"
        )
        with app.state.db.session() as db:
            job = db.scalar(select(ImportJob).where(ImportJob.id == job_id).with_for_update())
            if job and job.status in {"queued", "running"}:
                job.status, job.error_code, job.finished_at = "failed", code, now()
                db.commit()
