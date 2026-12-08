import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import App from "../App";

it("补齐存量游戏后显示简介、标签和来源，并保留用户标签编辑", async () => {
  const url = "https://store.steampowered.com/app/294100/";
  let ready = false;
  let refreshes = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    let data: unknown = {};
    if (path === "/capabilities") data = {
      mode: "real", game_metadata: true,
      modules: { recommendation: { available: false }, guide: { available: false }, personal_info: { available: false } },
    };
    if (path === "/me") data = {
      id: "test-user", username: "player", mode: "real",
      settings: { ai_context_consent: false, default_retention: "session" },
    };
    if (path === "/auth/csrf") data = { csrf_token: "metadata-fixture" };
    if (path === "/library-metadata/refresh") {
      expect(options?.method).toBe("POST");
      ready = true;
      refreshes++;
    }
    if (path.startsWith("/library-metadata")) data = {
      total: 1, missing: ready ? 0 : 1, queued: 0, running: 0, ready: ready ? 1 : 0, partial: 0, failed: 0,
      ai_fallback_available: false,
    };
    if (path === "/library") data = {
      items: [{
        id: "colony-entry", game_ref: "colony-game", platform: "steam", external_id: "294100",
        display_name: "测试经营游戏", ownership: "owned", facts: [{ type: "user_tags", value: "我的标签" }],
        store_metadata: ready ? {
          url, fetched_at: null, genres: ["模拟"],
          tags: { value: ["殖民模拟"], source: "steam_store", url },
          description: { value: "分派任务并管理殖民地。", source: "steam_store", url },
        } : null,
      }],
      total: 1, next_cursor: null,
    };
    return new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
  }));
  render(<App />);
  await screen.findByText(/资料待补 1 款/);
  fireEvent.click(screen.getByRole("button", { name: "完善游戏信息" }));
  await waitFor(() => expect(refreshes).toBe(1));
  await screen.findByText("已完善 1 款");
  fireEvent.click(screen.getByRole("button", { name: /测试经营游戏/ }));
  expect(await screen.findByText(/分派任务并管理殖民地/)).toBeVisible();
  expect(screen.getByText(/玩法标签 · 殖民模拟/)).toBeVisible();
  expect(screen.getAllByRole("link", { name: "Steam 商店" })[0]).toHaveAttribute("href", url);
  expect(screen.getByRole("textbox", { name: "类型或玩法标签" })).toHaveValue("我的标签");
});
