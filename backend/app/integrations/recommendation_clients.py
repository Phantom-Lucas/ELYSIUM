from __future__ import annotations

import json
from urllib.parse import urlsplit

import httpx

from ..core import AppError, Settings


class ChatCompletionModel:
    def __init__(self, settings: Settings, *, guide: bool = False, timeout_seconds: float | None = None):
        self.base_url = settings.recommendation_model_base_url.rstrip("/")
        self.key = settings.recommendation_model_api_key.strip()
        self.name = settings.recommendation_model.strip()
        self.guide = guide
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else (6 if guide else 8)

    @property
    def available(self) -> bool:
        return bool(self.key and self.name and urlsplit(self.base_url).scheme in {"http", "https"})

    async def json(self, instructions: str, data: dict, *, max_tokens: int = 800) -> dict:
        payload = {
            "model": self.name,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": max_tokens,
        }
        if urlsplit(self.base_url).hostname == "api.deepseek.com" and self.name.startswith(
            ("deepseek-flash", "deepseek-v4-")
        ):
            # Structured extraction leaves the token budget for the JSON answer.
            payload["thinking"] = {"type": "disabled"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.key}"},
                    json=payload,
                )
                response.raise_for_status()
                result = json.loads(response.json()["choices"][0]["message"]["content"])
                if not isinstance(result, dict):
                    raise TypeError("The model must return a JSON object")
                return result
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            code = "GUIDE_MODEL_UNAVAILABLE" if self.guide else "RECOMMENDATION_MODEL_UNAVAILABLE"
            label = "攻略" if self.guide else "推荐"
            reason = "transport" if isinstance(exc, httpx.HTTPError) else "invalid_response"
            raise AppError(503, code, f"{label}模型暂时无法返回有效结果", retryable=True, reason=reason) from None


RecommendationModel = ChatCompletionModel


class TavilySearch:
    def __init__(self, key: str):
        self.key = key.strip()
        self.available = bool(self.key)

    async def search(self, query: str, *, include_domains: list[str] | None = None) -> list[dict]:
        payload = {"query": query, "max_results": 3, "search_depth": "basic", "include_answer": False}
        if include_domains:
            payload["include_domains"] = include_domains
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {self.key}"},
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
        return [
            {key: item[key][:limit] for key, limit in (("url", 1800), ("title", 240), ("content", 2000))}
            for item in body.get("results", [])
            if isinstance(item, dict)
            and all(isinstance(item.get(key), str) for key in ("url", "title", "content"))
        ][:3]


STEAM_SPY_URL = "https://steamspy.com/api.php"


async def fetch_steam_estimate(client: httpx.AsyncClient, app_id: int) -> dict:
    response = await client.get(STEAM_SPY_URL, params={"request": "appdetails", "appid": app_id})
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or body.get("appid") != app_id:
        return {}
    data = {}
    for field in ("average_forever", "median_forever"):
        value = body.get(field)
        if type(value) is int and value > 0:
            data[field] = value
    tags = body.get("tags")
    if isinstance(tags, dict):
        popular = sorted(
            (
                (name, votes)
                for name, votes in tags.items()
                if isinstance(name, str) and type(votes) is int and votes > 0
            ),
            key=lambda tag: (-tag[1], tag[0]),
        )
        data["tags"] = [name[:64] for name, _ in popular[:12]]
    if data:
        # Use the public AppID-specific URL to make each baseline inspectable.
        data["url"] = f"{STEAM_SPY_URL}?request=appdetails&appid={app_id}"
        if isinstance(body.get("name"), str) and body["name"].strip():
            data["name"] = body["name"].strip()[:200]
    return data
