import { beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

let items: Array<Record<string, unknown>>;
let revision: number;
let rejectSave: boolean;
let requests: ReturnType<typeof vi.fn>;
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  items = []; revision = 0; rejectSave = false;
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    const body = options?.body ? JSON.parse(String(options.body)) : {};
    let payload: unknown;
    if (path === "/capabilities") payload = { mode: "unified", modules: { personal_info: { available: true }, recommendation: { available: false }, guide: { available: false } } };
    else if (path === "/me") payload = { id: "person", mode: "real", username: "player", settings: {} };
    else if (path === "/library") payload = { items: [{ id: "entry-1", game_ref: "ref-1", display_name: "我的游戏", platform: "manual", external_id: null, ownership: "owned", revision: 1, hidden: false, archived: false, facts: [], platform_data: null }], next_cursor: null };
    else if (path === "/suggested-queue") payload = { items: [] };
    else if (path === "/auth/csrf") payload = { csrf_token: "records-csrf" };
    else if (path === "/personal-info/profile") payload = { availability: "empty", revision: 0, items: [] };
    else if (path === "/personal-info/games/entry-1") payload = { availability: items.length ? "available" : "empty", revision, items };
    else if (path === "/personal-info/policies") payload = { items: [{ category: "*", mode: "manual", revision: 0 }] };
    else if (["/personal-info/proposals", "/personal-info/changes"].includes(path)) payload = { items: [], next_cursor: null };
    else if (path === "/personal-info/items" && options?.method === "POST") {
      if (rejectSave) return new Response(JSON.stringify({ error: { code: "REVISION_CONFLICT", message: "记录已更新，请刷新后比较" } }), { status: 409 });
      expect(body.scope).toBe("game");
      expect(body.library_entry_id).toBe("entry-1");
      expect(body.expected_revision).toBe(revision);
      revision++;
      const item = { item_id: crypto.randomUUID(), scope: "game", library_entry_id: "entry-1", category: body.category, value: body.value,
        revision, locked: false, sources: [{ kind: "user" }], updated_at: "2026-12-01T04:00:00Z" };
      items.push(item);
      payload = { status: "applied", revision, item, change_id: crypto.randomUUID() };
    } else throw new Error("Unexpected record request: " + options?.method + " " + path);
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", requests);
});

async function detail() {
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /我的游戏，/ }));
  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith("/games/entry-1"))).toBe(true));
}

it("状态、章节、进度和目标快捷入口保存真实条目，重新打开仍保留并显示更新时间", async () => {
  await detail();
  for (const [button, category, text] of [["记录状态", "游玩状态", "游玩中"], ["记录进度", "当前进度", "已击败第一位 Boss"], ["记录目标", "当前目标", "探索下一片区域"]]) {
    fireEvent.click(screen.getByRole("button", { name: button }));
    expect(await screen.findByLabelText("类别")).toHaveValue(category);
    if (category === "当前进度") {
      fireEvent.input(screen.getByLabelText("章节或区域"), { target: { value: "第三章" } });
    }
    fireEvent.input(screen.getByLabelText(category === "当前进度" ? "当前进展" : "内容"), { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
    await screen.findByText("个人记录已保存。");
    expect(screen.getByText(text, { exact: category !== "当前进度" })).toBeInTheDocument();
  }
  expect(items).toHaveLength(3);
  expect(items[1]).toMatchObject({ value: { chapter: "第三章", milestone: "已击败第一位 Boss" } });
  expect(document.querySelectorAll('[data-extension="record-updated"]')).toHaveLength(3);
  expect(screen.queryByText(/画像管理为预留模块/)).toBeNull();
  cleanup();
  await detail();
  expect(await screen.findByText(/第三章.*已击败第一位 Boss/)).toBeInTheDocument();
  expect(screen.getByText("探索下一片区域")).toBeInTheDocument();
  expect(requests.mock.calls.filter(([, options]) => options?.method === "POST" && String(options.body).includes("library_entry_id"))).toHaveLength(3);
});

it("版本冲突时保留个人记录表单和中文输入，重试成功前不显示已保存", async () => {
  await detail();
  fireEvent.click(screen.getByRole("button", { name: "记录进度" }));
  const field = await screen.findByLabelText("当前进展");
  fireEvent.input(field, { target: { value: "尚未保存的中文进度" } });
  rejectSave = true;
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  await screen.findByText("记录已更新，请刷新后比较");
  expect(screen.getByLabelText("当前进展")).toHaveValue("尚未保存的中文进度");
  expect(screen.queryByText("个人记录已保存。")).toBeNull();
  expect(items).toHaveLength(0);
  rejectSave = false;
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  await screen.findByText("个人记录已保存。");
  expect(items).toHaveLength(1);
});

it("自由条目使用独立标题和内容保存，并在游戏详情中显示", async () => {
  await detail();
  fireEvent.click(screen.getByRole("button", { name: "+ 添加记录" }));
  const category = await screen.findByLabelText("类别");
  expect(screen.getByRole("option", { name: "游玩环境" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: "当前章节" })).toBeNull();
  fireEvent.change(category, { target: { value: "自由条目" } });
  expect(screen.getByText(/已使用 0\/3 条/)).toBeInTheDocument();
  fireEvent.input(screen.getByLabelText("条目标题"), { target: { value: "合作条件" } });
  fireEvent.input(screen.getByLabelText("内容"), { target: { value: "平时只用文字交流" } });
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByText("合作条件：平时只用文字交流")).toBeInTheDocument();
  expect(items[0]).toMatchObject({
    category: "自由条目", value: { title: "合作条件", detail: "平时只用文字交流" },
  });
});

it("游玩环境在同一条记录中保存版本、难度、模式和模组", async () => {
  await detail();
  fireEvent.click(screen.getByRole("button", { name: "记录环境" }));
  expect(await screen.findByLabelText("类别")).toHaveValue("游玩环境");
  for (const [label, value] of [["游戏版本", "1.4.4"], ["难度", "专家"], ["游戏模式", "多人"], ["模组", "灾厄"]])
    fireEvent.input(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByText(/游戏版本：1\.4\.4.*模组：灾厄/)).toBeInTheDocument();
  expect(items[0]).toMatchObject({
    category: "游玩环境", value: { version: "1.4.4", difficulty: "专家", mode: "多人", mods: "灾厄" },
  });
});
