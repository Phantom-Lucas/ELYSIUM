import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import App from "../App";
import type { Message } from "../api/client";

it("攻略沿用剧透范围并从回答打开带原话的画像提案，支持逐项编辑", async () => {
  const sources: FakeSource[] = [];
  class FakeSource extends EventTarget {
    constructor(public url: string) {
      super();
      sources.push(this);
    }
    close() {}
  }
  const game = {
    id: "portal-entry", game_ref: "portal-ref", external_id: "620", platform: "steam",
    identity_status: "resolved", display_name: "Portal 2", ownership: "owned", archived: false,
    hidden: false, revision: 1, platform_data: null, personal_info: { availability: "available" },
  };
  const chat = {
    id: "portal-guide", kind: "guide", game_ref: game.game_ref, title: "Portal 2 攻略",
    revision: 1, retention: "session", context_available: true,
  };
  const requests: Record<string, unknown>[] = [];
  const messages: Message[] = [];
  const profileNotice = { target: "game", status: "pending_review", categories: ["当前进度", "当前目标"], proposal_id: "proposal-1" } as const;
  let reviewed = false;
  vi.stubGlobal("EventSource", FakeSource);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    let payload: unknown = {};
    if (path === "/capabilities") payload = {
      mode: "real", steam_configured: true,
      modules: {
        recommendation: { available: true }, guide: { available: true }, personal_info: { available: true },
      },
    };
    else if (path === "/me") payload = {
      id: "guide-player", username: "player", settings: { ai_context_consent: true, default_retention: "session" },
    };
    else if (path === "/library") payload = {
      items: [game], total: 1, next_cursor: null, stats: { games: 1, playtime_minutes: 0 },
    };
    else if (path === "/auth/csrf") payload = { csrf_token: "guide-csrf" };
    else if (path === "/chat-sessions" && options?.method === "POST") {
      expect(JSON.parse(String(options.body))).toEqual({ kind: "guide", game_ref: "portal-ref" });
      payload = chat;
    } else if (path === "/chat-sessions") payload = { items: [] };
    else if (path.endsWith("/turns")) {
      requests.push(JSON.parse(String(options?.body)));
      payload = {
        request_id: `guide-${requests.length}`, session_id: chat.id, status: "queued",
        events_url: `/api/v1/requests/guide-${requests.length}/events`,
      };
    } else if (path.endsWith("/messages")) payload = { items: messages };
    else if (path === "/personal-info/profile") payload = { availability: "available", revision: 1, items: [{
      item_id: "guide-defaults", category: "攻略帮助偏好",
      value: { help_depth: "detailed", spoiler_scope: "current_game" }, locked: false, revision: 1,
    }] };
    else if (path === "/personal-info/policies") payload = { items: [{ category: "*", mode: "review", revision: 1 }] };
    else if (path === "/personal-info/proposals" && !reviewed) payload = { items: [{
      proposal_id: profileNotice.proposal_id, target: "game", library_entry_id: game.id,
      status: "pending_review", base_revision: 0, proposal_revision: 1,
      operations: [
        { operation_id: "position", op: "add", category: "当前进度", after: "已到达测试室" },
        { operation_id: "goal", op: "add", category: "当前目标", after: "练习动量" },
      ],
      evidence_refs: [{ excerpt: "我已经到达测试室" }],
    }] };
    else if (path === "/personal-info/proposals/proposal-1" && options?.method === "PATCH") {
      expect(JSON.parse(String(options.body))).toMatchObject({
        proposal_revision: 1,
        operations: [{ operation_id: "position", after: "已到达第 15 号测试室" }, { operation_id: "goal", after: "练习动量" }],
      });
      payload = { status: "pending_review", proposal_revision: 2 };
    } else if (path.endsWith("/proposal-1/review")) {
      expect(JSON.parse(String(options?.body))).toEqual({ proposal_revision: 2, decision: "accept" });
      reviewed = true;
      payload = { status: "applied", proposal_revision: 3 };
    } else if (path.startsWith("/personal-info")) payload = { availability: "empty", items: [] };
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  }));
  const { container } = render(<App />);
  await waitFor(() => expect(container.querySelector('[data-action="detail"][data-id="620"]')).toBeInTheDocument());
  fireEvent.click(container.querySelector('[data-action="detail"][data-id="620"]')!);
  fireEvent.click(container.querySelector('[data-action="guide"]')!);
  await screen.findByLabelText("游戏版本 · 可选");
  expect(screen.getByRole("checkbox", { name: "使用这款游戏的已有个人记录" })).not.toBeChecked();
  expect(screen.getByLabelText("帮助程度")).toHaveValue("具体步骤");
  expect(screen.getByLabelText("剧透范围")).toHaveValue("仅讨论本题，不涉及后续");
  fireEvent.change(screen.getByLabelText("帮助程度"), { target: { value: "给个方向" } });
  fireEvent.change(screen.getByLabelText("剧透范围"), { target: { value: "当前进度以内" } });
  fireEvent.input(screen.getByLabelText("游戏版本 · 可选"), { target: { value: "1.0" } });
  fireEvent.click(screen.getByRole("checkbox", { name: "使用这款游戏的已有个人记录" }));
  fireEvent.input(screen.getByRole("textbox", { name: "攻略问题" }), { target: { value: "这一关能给个方向吗？" } });
  fireEvent.click(screen.getByRole("button", { name: "发送 ↑" }));
  await waitFor(() => expect(sources).toHaveLength(1));
  expect(requests[0]).toMatchObject({
    action: "ask", game_version: "1.0", use_personal_record: true,
    spoiler_scope: "current_progress", help_depth: "hint",
  });
  await act(async () => {
    sources[0].dispatchEvent(new MessageEvent("status", {
      data: JSON.stringify({ data: { stage: "guide_verify", message: "正在核对答案与版本" } }),
    }));
  });
  expect(screen.getByText("正在核对答案与版本")).toBeVisible();
  const source = {
    source_id: "guide-source-1", kind: "web", url: "https://steamcommunity.com/app/620/guides/",
    excerpt: "", retrieved_at: "2026-12-07T00:00:00Z", applicability: "本轮攻略依据",
  };
  async function answer(position: number, text: string, depth: string) {
    messages.push({ id: `reply-${position}`, request_id: `guide-${position}`, role: "assistant",
      content: text, created_at: "2026-12-07T00:00:00Z",
      personal_updates: position === 2 ? [{ ...profileNotice, categories: [...profileNotice.categories] }] : [],
    });
    await act(async () => {
      sources[position - 1].dispatchEvent(new MessageEvent("result", { data: JSON.stringify({ data: {
        kind: "answer", content: text, candidates: [], evidence: [source],
        guide: { depth, spoiler_scope: "current_progress", game_version: "1.0", mode: null, partial: position === 2,
          partial_reason: position === 2 ? "还缺少这个版本的详细说明。" : null,
          steps: [{ text, source_ids: [source.source_id] }, ...(position === 2 ? [{
            text: "可以先在安全位置观察一次，再调整自己的尝试。", basis: "practical_tip", source_ids: [],
          }] : [])] },
      } }) }));
    });
  }
  await answer(1, "先观察墙面的可用区域。", "hint");
  const firstStep = await screen.findByText("先观察墙面的可用区域。");
  expect(firstStep).toBeVisible();
  const firstSource = screen.getByRole("link", { name: "来源 1 · steamcommunity.com" });
  expect(firstSource).toHaveAttribute("href", source.url);
  expect(firstSource.closest("p")).toBe(firstStep);
  fireEvent.click(screen.getByRole("button", { name: "再具体一点" }));
  await waitFor(() => expect(sources).toHaveLength(2));
  expect(requests[1]).toMatchObject({ action: "deepen", game_version: "1.0", spoiler_scope: "current_progress" });
  expect(requests[1]).not.toHaveProperty("help_depth");
  await answer(2, "检查能否在同一房间内改变速度。", "detailed");
  expect(await screen.findByText("具体步骤 · 当前进度以内 · 版本 1.0")).toBeVisible();
  expect(screen.getByText("还缺少这个版本的详细说明。")).toBeVisible();
  expect(screen.getByText("玩法建议").closest("p")).toBe(screen.getByText("可以先在安全位置观察一次，再调整自己的尝试。"));
  expect(screen.getByText("先观察墙面的可用区域。")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "查看修改建议" }));
  expect(await screen.findByText(/依据：我已经到达测试室/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "编辑后接受" }));
  expect(screen.getByLabelText("当前目标")).toHaveValue("练习动量");
  fireEvent.input(screen.getByLabelText("当前进展"), { target: { value: "已到达第 15 号测试室" } });
  fireEvent.click(screen.getByRole("button", { name: "保存并接受" }));
  await screen.findByText("修改已保存并接受。");
});
