import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { expect, it, vi } from "vitest";
import App from "../App";

it("原稿的自定义时间通过 Agent 接口提交，首次会话的 SSE 消息正确回显", async () => {
  let answered = false;
  let body: Record<string, unknown> | null = null;
  const sources: FakeSource[] = [];
  class FakeSource extends EventTarget {
    static CLOSED = 2;
    readyState = 1;
    constructor(public url: string) {
      super();
      sources.push(this);
    }
    close() {
      this.readyState = 2;
    }
  }
  vi.stubGlobal("EventSource", FakeSource);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname.replace(
        "/api/v1",
        "",
      );
      let payload: unknown = {};
      if (path === "/capabilities")
        payload = {
          mode: "demo",
          steam_configured: true,
          modules: {
            recommendation: { available: true },
            guide: { available: false },
            personal_info: { available: false },
          },
        };
      else if (path === "/me")
        payload = {
          id: "user",
          username: "player",
          settings: { ai_context_consent: true, default_retention: "session" },
        };
      else if (path === "/library")
        payload = {
          items: [],
          total: 0,
          next_cursor: null,
          stats: { games: 0, playtime_minutes: 0 },
        };
      else if (path === "/auth/csrf") payload = { csrf_token: "csrf-test" };
      else if (path === "/chat-sessions")
        payload =
          options?.method === "POST"
            ? {
                id: "new-chat",
                kind: "recommendation",
                game_ref: null,
                title: "新的推荐",
                retention: "session",
                revision: 1,
                context_available: true,
              }
            : { items: [] };
      else if (path.endsWith("/turns")) {
        body = JSON.parse(options!.body as string);
        payload = {
          request_id: "request-1",
          session_id: "new-chat",
          status: "queued",
          events_url: "/api/v1/requests/request-1/events",
        };
      } else if (path.endsWith("/messages"))
        payload = {
          items: answered
            ? [
                {
                  id: "reply",
                  role: "assistant",
                  content: "首轮回答已保存到正确会话",
                  request_id: "request-1",
                  created_at: "2026-11-30T00:00:00Z",
                },
              ]
            : [],
        };
      return new Response(JSON.stringify(payload), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: "找一款游戏，进入推荐" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "自定义" }));
  fireEvent.input(screen.getByLabelText("本次可用时间"), {
    target: { value: "45 分钟" },
  });
  fireEvent.input(screen.getByRole("textbox", { name: "推荐需求" }), {
    target: { value: "今晚想轻松一点" },
  });
  fireEvent.click(screen.getByRole("button", { name: "开始推荐 ↑" }));
  await waitFor(() => expect(sources).toHaveLength(1));
  expect(body).toMatchObject({
    action: "recommend",
    conditions: { available_minutes: 45 },
  });
  await act(async () => {
    sources[0].dispatchEvent(new MessageEvent("status", {
      data: JSON.stringify({ data: { stage: "search", message: "正在核查候选游戏的单局时长" } }),
    }));
  });
  expect(screen.getByText("正在核查候选游戏的单局时长")).toBeVisible();
  answered = true;
  await act(async () => {
    sources[0].dispatchEvent(
      new MessageEvent("result", {
        data: JSON.stringify({
          data: {
            kind: "recommendation_batch",
            content: "首轮回答已保存到正确会话",
            candidates: [{
              game_ref: "fixture-game", title: "搜索样例", rank: 1, ownership: "owned",
              reason: "来源说明可在本次时限内游玩。",
              limitations: ["这款游戏的难度随模式而变化"],
              evidence: [{
                url: "https://store.steampowered.com/app/620/", excerpt: "A run takes 20 minutes.",
                applicability: "单局用时",
              }],
            }],
            evidence: [],
            state_patch: {},
          },
        }),
      }),
    );
  });
  expect(
    await screen.findByText("首轮回答已保存到正确会话"),
  ).toBeInTheDocument();
  expect(screen.getByText("这款游戏的难度随模式而变化。")).toBeVisible();
  fireEvent.click(screen.getByText("查看推荐依据"));
  expect(screen.getByRole("link", { name: "单局用时 · store.steampowered.com" }))
    .toHaveAttribute("href", "https://store.steampowered.com/app/620/");
  expect(sources[0].readyState).toBe(2);
});

it("游戏库分析可单独授权、发起后台刷新并查看已有统计", async () => {
  const account = {
    id: "user", username: "player", mode: "real",
    settings: { ai_context_consent: false, default_retention: "session" },
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    let payload: unknown = {};
    if (path === "/capabilities") payload = {
      mode: "unified", library_analysis: true, steam_configured: false,
      modules: {
        recommendation: { available: false }, guide: { available: false }, personal_info: { available: false },
      },
    };
    if (path === "/me") payload = account;
    if (path === "/library") payload = { items: [], total: 0, next_cursor: null };
    if (path === "/auth/csrf") payload = { csrf_token: "analysis-csrf" };
    if (path === "/me/settings") {
      expect(JSON.parse(String(options?.body))).toEqual({ ai_context_consent: true });
      payload = { ...account, settings: { ...account.settings, ai_context_consent: true } };
    }
    if (path === "/library-analysis") payload = { status: "empty", stale: false, updated_at: null, result: null };
    if (path === "/library-analysis/refresh") {
      expect(options?.method).toEqual("POST");
      payload = {
        status: "queued", stale: false, updated_at: "2026-12-07T00:00:00Z",
        result: { total: 105, played: 45, with_baseline: 28,
          preferences: [{ tag: "探索", sample_count: 9, examples: ["示例游戏"] }] },
      };
    }
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  }));
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "游戏库分析" }));
  expect(await screen.findByRole("button", { name: "开始分析" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "同意 AI 授权" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "开始分析" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "开始分析" }));
  expect(await screen.findByText("已分析 105 款 · 有游玩记录 45 款 · 可对比群体时长 28 款")).toBeVisible();
  expect(screen.getByText("探索 · 9 款样本 · 示例游戏")).toBeVisible();
  expect(screen.getByRole("button", { name: "刷新分析" })).toBeDisabled();
});
