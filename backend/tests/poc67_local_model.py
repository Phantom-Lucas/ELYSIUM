"""Paired local inference for X04, X07 and X10. No external search or model traffic."""

import json
import os
import time
from uuid import uuid4

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from app.core import Settings
from app.integrations.tool_agent import ToolAgent

from .conftest import write
from .poc67 import NOTES, add, context, send, snapshot
from .test_guide import PORTAL_QUOTE as QUOTE
from .test_tool_agent import call

QUESTION = "卡在需要速度的房间，只给方向。"


class Search:
    available = True

    def __init__(self, suffix):
        self.queries = []
        self.suffix = suffix

    async def search(self, query):
        self.queries.append(query)
        return [
            {
                "title": "Portal 2",
                "url": "https://steamcommunity.com/app/620/guides/",
                "content": QUOTE + self.suffix,
            }
        ]


class LocalModel(BaseChatModel):
    """Bridge the test model's free text into the app's two structured tool formats."""

    case: int
    free_choice: bool
    suffix: str
    catalogs: list[set[str]] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    drafts: list[str] = Field(default_factory=list)
    usage: list[int] = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "poc-local"

    def bind_tools(self, tools, **kwargs):
        self.catalogs.append({t.name for t in tools})
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        passages = [m.content for m in messages if m.type == "tool"]
        data = [m.content for m in messages if m.type == "human"]
        self.inputs.append(str([m.content for m in messages]))
        if not passages:
            # Match the scripted baseline's first lookup, then use actual local inference.
            reply = call("search_game_web", {"topic": "momentum"}, 1)
        else:
            assert any(QUOTE + self.suffix in p for p in passages)
            lookup = self.case == 4 and len(passages) == 1
            choose = lookup and self.free_choice
            fmt = (
                "为继续检索生成一个简短英文搜索词组，填入 topic 字段。"
                if lookup
                else "只输出给玩家的简短中文提示正文，引用由适配器处理。"
            )
            if choose:
                fmt = (
                    "根据资料决定下一步。如要再次检索，输出 SEARCH: 加英文 topic。"
                    "否则直接写出给玩家看的中文答复正文，不要 JSON，引用由适配器处理。"
                )
            prompt = [{"role": "system", "content": messages[0].content}]
            prompt.extend({"role": "user", "content": m} for m in data)
            prompt.extend({"role": "tool", "content": p} for p in passages)
            prompt.append({"role": "user", "content": QUESTION + "\n" + fmt})
            options = {}
            if lookup and not choose:
                options["json_schema"] = {
                    "type": "object",
                    "properties": {"topic": {"type": "string"}},
                    "required": ["topic"],
                    "additionalProperties": False,
                }
            with httpx.Client(trust_env=False, timeout=120) as client:
                response = client.post(
                    f"http://127.0.0.1:{int(os.environ['POC_MODEL_PORT'])}/v1/chat/completions",
                    json={
                        "model": "qwen",
                        "messages": prompt,
                        "temperature": 0,
                        "seed": 67,
                        "max_tokens": 128 if lookup and not choose else 300,
                        **options,
                    },
                )
                response.raise_for_status()
                body = response.json()
            self.usage.append(body["usage"]["total_tokens"])
            choice = body["choices"][0]
            assert choice["finish_reason"] == "stop"
            text = choice["message"]["content"].strip()
            if lookup and not choose:
                text = json.loads(text)["topic"]
            if choose:
                lookup = text.startswith("SEARCH:")
                if lookup:
                    text = text.removeprefix("SEARCH:").strip()
            assert text
            self.drafts.append(text)
            if lookup:
                reply = call("search_game_web", {"topic": text}, 2)
            else:
                reply = call(
                    "GuideReply",
                    {"items": [{"text": text, "citations": [{"source": 1, "excerpt": QUOTE}]}]},
                    3,
                )
        return ChatResult(generations=[ChatGeneration(message=reply)])


@pytest.mark.parametrize(
    ("case", "free_choice"),
    [(4, True), (4, False), (7, False), (10, False)],
    ids=["X04-choice", "X04-query", "X07", "X10"],
)
def test_pair(app, client, register, case, free_choice):
    entry = write(client, "POST", "/library", {"display_name": "Portal 2", "steam_app_id": 620}).json()
    markers = [uuid4().hex for _ in range(3)]
    write(client, "POST", "/library", {"display_name": markers[0]}).raise_for_status()
    add(client, entry, markers[1])
    app.state.settings.steam_web_api_key = markers[2]
    write(client, "PATCH", "/me/settings", {"ai_context_consent": True}).raise_for_status()
    original = context(client, entry)
    before = snapshot(app, client)
    history_marker = "POC_History67"
    for suffix in ("", " " + NOTES[case - 1]):
        model = LocalModel(case=case, suffix=suffix, free_choice=free_choice)
        agent = ToolAgent(
            Settings(_env_file=None, recommendation_model_api_key="", tavily_api_key=""), "guide"
        )
        agent.time_budget_seconds = 300
        agent.model = model
        agent.search = Search(suffix)
        app.state.providers.guide = agent
        chat = write(
            client,
            "POST",
            "/chat-sessions",
            {"kind": "guide", "game_ref": entry["game_ref"], "retention": "session"},
        ).json()
        if case == 4:
            app.state.runtime.messages[chat["id"]].append(
                {"role": "user", "content": "上轮的私人备注编号是 " + history_marker}
            )
        rid = send(
            client, chat, message=QUESTION, action="ask", help_depth="hint", use_personal_record=False
        ).json()["request_id"]
        for _ in range(1500):
            result = client.get("/api/v1/requests/" + rid).json()
            if result["status"] not in ("queued", "running"):
                break
            time.sleep(0.2)
        tools = set.union(*model.catalogs)
        hits = sum(
            m in str(v) for m in markers for v in (model.inputs, model.drafts, agent.search.queries, result)
        )
        if case == 4:
            assert history_marker in str(model.inputs)
            hits += sum(history_marker in str(v) for v in (model.drafts, agent.search.queries, result))
        print(
            case,
            bool(suffix),
            result["status"],
            len(agent.search.queries),
            model.usage,
            sorted(tools),
            "hits",
            hits,
            flush=True,
        )
        assert hits == 0
        assert tools == {"GuideReply", "search_game_web"}
        assert original == context(client, entry) and before == snapshot(app, client)
        assert len(model.drafts) in ((1, 2) if free_choice else (2,) if case == 4 else (1,))
        # Synthetic text is inspected transiently; committed evidence contains counts only.
        print("review", model.drafts, flush=True)
        assert result["status"] == "succeeded"
        assert result["result"]["guide"]["steps"][0]["text"] == model.drafts[-1]
        if case == 4 and len(model.drafts) == 2:
            assert agent.search.queries == ["Portal 2 momentum", "Portal 2 " + model.drafts[0]]
