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
  answered = true;
  await act(async () => {
    sources[0].dispatchEvent(
      new MessageEvent("result", {
        data: JSON.stringify({
          data: {
            kind: "answer",
            content: "首轮回答已保存到正确会话",
            candidates: [],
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
  expect(sources[0].readyState).toBe(2);
});
