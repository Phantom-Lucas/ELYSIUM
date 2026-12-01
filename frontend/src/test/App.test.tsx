import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";
import type { Game } from "../api/client";

const initial: Game = {
  id: "game-1",
  game_ref: "ref-1",
  display_name: "Terraria",
  platform: "steam",
  external_id: "105600",
  identity_status: "resolved",
  ownership: "owned",
  hidden: false,
  archived: false,
  revision: 1,
  platform_data: {
    name: "Terraria",
    app_id: 105600,
    image_ref: null,
    playtime_minutes: 120,
    fetched_at: "2026-11-27T00:00:00Z",
  },
  personal_info: { availability: "not_implemented" },
};
let entries: Game[];
let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  entries = [initial];
  fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    let payload: unknown = {};
    if (path === "/me")
      payload = {
        id: "user-1",
        username: "demo",
        settings: { ai_context_consent: false, default_retention: "session" },
      };
    else if (path === "/capabilities")
      payload = {
        mode: "demo",
        steam_configured: true,
        modules: {
          recommendation: { available: false },
          guide: { available: false },
          personal_info: { available: false },
        },
      };
    else if (path.endsWith("/turns") || path.startsWith("/personal-info/"))
      return new Response(
        JSON.stringify({
          error: { code: "MODULE_NOT_IMPLEMENTED", message: "该模块尚未接入" },
        }),
        { status: 501, headers: { "Content-Type": "application/json" } },
      );
    else if (path === "/auth/csrf") payload = { csrf_token: "csrf-test" };
    else if (path === "/library" && options?.method === "POST") {
      expect(new Headers(options.headers).get("X-CSRF-Token")).toBe(
        "csrf-test",
      );
      const body = JSON.parse(options.body as string);
      const created = {
        ...initial,
        id: "game-2",
        game_ref: "ref-2",
        display_name: body.display_name,
        platform: "manual",
        external_id: null,
        platform_data: null,
      };
      entries = [...entries, created];
      payload = created;
    } else if (path === "/library") {
      const filtered = entries.filter((game) =>
        game.display_name
          .toLowerCase()
          .includes((url.searchParams.get("q") || "").toLowerCase()),
      );
      payload = {
        items: filtered,
        total: filtered.length,
        next_cursor: null,
        stats: { games: entries.length, playtime_minutes: 120 },
      };
    } else if (path === "/chat-sessions")
      payload =
        options?.method === "POST"
          ? {
              id: "chat-1",
              kind: "recommendation",
              title: "推荐新会话",
              game_ref: null,
              retention: "session",
              revision: 1,
              context_available: true,
            }
          : { items: [] };
    else if (path.endsWith("/messages")) payload = { items: [] };
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
});

describe("原稿界面连接真实服务", () => {
  it("搜索全部已加载游戏，仍保留推荐和添加入口", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.input(screen.getByRole("textbox", { name: "搜索全部游戏" }), {
      target: { value: "not present" },
    });
    await screen.findByText("没有匹配的游戏。可以调整搜索，或添加游戏。");
    expect(
      screen.getByRole("button", { name: "导入或补录游戏" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "找一款游戏，进入推荐" }),
    ).toBeEnabled();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("ownership=all"),
      ),
    ).toBe(true);
  });
  it("完整手动表单提交服务请求，进入详情后可返回游戏库", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(screen.getByRole("button", { name: "导入或补录游戏" }));
    fireEvent.click(screen.getByRole("button", { name: /手动添加/ }));
    expect(screen.getByLabelText("类型与玩法标签")).toBeInTheDocument();
    expect(screen.getByLabelText("关于这款游戏的个人记录")).toBeInTheDocument();
    fireEvent.input(screen.getByLabelText("游戏名称"), {
      target: { value: "My manual game" },
    });
    fireEvent.click(screen.getByRole("button", { name: "添加游戏" }));
    await screen.findByRole("heading", { name: "My manual game" });
    fireEvent.click(screen.getByRole("button", { name: "‹ 返回游戏库" }));
    expect(
      screen.getByRole("button", { name: /My manual game/ }),
    ).toBeInTheDocument();
  });
  it("推荐入口与原稿相同，接口未接入时不伪造回答", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(
      screen.getByRole("button", { name: "找一款游戏，进入推荐" }),
    );
    await screen.findByRole("heading", { name: "接下来，玩点什么？" });
    fireEvent.click(screen.getByRole("button", { name: "+ 新建聊天" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, options]) =>
            String(input).endsWith("/chat-sessions") &&
            options?.method === "POST",
        ),
      ).toBe(true),
    );
    fireEvent.input(screen.getByRole("textbox", { name: "推荐需求" }), {
      target: { value: "只有半小时" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始推荐 ↑" }));
    await screen.findByText("推荐 Agent 仅预留接口，尚未接入。");
    expect(document.querySelector(".el-answer")).toBeNull();
  });
  it("接受修改调用对应审核接口，501 时不改变展示数据", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(screen.getByRole("button", { name: "Max" }));
    expect(screen.getByText("喜欢探索隐藏区域和自由建造")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "待审核修改 · 2" }));
    fireEvent.click(screen.getAllByRole("button", { name: "接受修改" })[0]);
    await screen.findByText("该模块尚未接入");
    expect(screen.getAllByRole("button", { name: "接受修改" })).toHaveLength(2);
    const review = fetchMock.mock.calls.find(([input]) => String(input).endsWith("/review"));
    expect(review?.[0]).toMatch(/\/personal-info\/proposals\/[0-9a-f-]{36}\/review$/);
    expect(JSON.parse(review?.[1]?.body as string)).toEqual({ proposal_revision: 1, decision: "accept" });
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/personal-info/profile"))).toBe(false);
  });
  it("条目保存、锁定与移除逐项调用写接口，失败保留编辑内容", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(screen.getByRole("button", { name: "Max" }));
    fireEvent.click(screen.getAllByRole("button", { name: "编辑" })[0]);
    const content = screen.getByLabelText("内容");
    fireEvent.input(content, { target: { value: "修改尚未保存" } });
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
    await screen.findByText("该模块尚未接入");
    expect(screen.getByLabelText("内容")).toHaveValue("修改尚未保存");
    const save = fetchMock.mock.calls.find(([input, options]) => /\/personal-info\/items\/[0-9a-f-]{36}$/.test(String(input)) && options?.method === "PATCH");
    expect(JSON.parse(save?.[1]?.body as string)).toMatchObject({ scope: "global", category: "玩法偏好", value: "修改尚未保存", expected_revision: 1 });
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    fireEvent.click(screen.getAllByRole("button", { name: "锁定" })[0]);
    await waitFor(() => expect(fetchMock.mock.calls.some(([input, options]) => String(input).endsWith("/lock") && options?.method === "PATCH")).toBe(true));
    fireEvent.click(screen.getAllByRole("button", { name: "移除" })[0]);
    await waitFor(() => expect(fetchMock.mock.calls.some(([input, options]) => String(input).includes("/personal-info/items/") && options?.method === "DELETE")).toBe(true));
    expect(screen.getByText("喜欢探索隐藏区域和自由建造")).toBeInTheDocument();
  });
  it("新建单款游戏记录携带库条目 UUID，策略失败后恢复原选择", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(screen.getByRole("button", { name: /Terraria/ }));
    fireEvent.click(screen.getByRole("button", { name: "+ 添加记录" }));
    fireEvent.input(screen.getByLabelText("内容"), { target: { value: "准备挑战 Boss" } });
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
    await screen.findByText("该模块尚未接入");
    const add = fetchMock.mock.calls.find(([input, options]) => String(input).endsWith("/personal-info/items") && options?.method === "POST");
    expect(JSON.parse(add?.[1]?.body as string)).toMatchObject({ scope: "game", library_entry_id: "game-1", category: "当前目标", value: "准备挑战 Boss", expected_revision: 0 });
    fireEvent.click(screen.getByRole("button", { name: "Max" }));
    fireEvent.click(screen.getByRole("button", { name: "管理设置" }));
    fireEvent.change(screen.getByLabelText("管理模式"), { target: { value: "AI 管理" } });
    await screen.findByText("该模块尚未接入");
    expect(screen.getByLabelText("管理模式")).toHaveValue("部分 AI 管理");
    const policy = fetchMock.mock.calls.find(([input, options]) => String(input).endsWith("/personal-info/policies") && options?.method === "PATCH");
    expect(JSON.parse(policy?.[1]?.body as string)).toEqual({ category: "*", mode: "automatic", expected_revision: 0 });
  });
  it("编辑后接受先修改提案，修改失败时不继续审核", async () => {
    render(<App />);
    await screen.findByRole("button", { name: /Terraria/ });
    fireEvent.click(screen.getByRole("button", { name: "Max" }));
    fireEvent.click(screen.getByRole("button", { name: "待审核修改 · 2" }));
    fireEvent.click(screen.getAllByRole("button", { name: "编辑后接受" })[0]);
    fireEvent.input(screen.getByLabelText("修改后内容"), { target: { value: "新的偏好" } });
    fireEvent.click(screen.getByRole("button", { name: "保存并接受" }));
    await screen.findByText("该模块尚未接入");
    expect(fetchMock.mock.calls.some(([input, options]) => /\/personal-info\/proposals\/[0-9a-f-]{36}$/.test(String(input)) && options?.method === "PATCH")).toBe(true);
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/review"))).toBe(false);
  });
});
