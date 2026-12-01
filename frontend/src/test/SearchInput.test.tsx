import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import App from "../App";
import type { Game } from "../api/client";

function game(id: number, name: string, tags = "动作"): Game {
  return {
    id: `entry-${id}`, game_ref: `ref-${id}`, display_name: name,
    platform: "manual", external_id: null, identity_status: "unresolved",
    ownership: "owned", hidden: false, archived: false, revision: 1,
    platform_data: null, personal_info: { availability: "not_implemented" },
    facts: [{ id: `fact-${id}`, type: "user_tags", value: tags, source_kind: "user", source_url: null, fetched_at: "2026-12-01T00:00:00Z", availability: "available" }],
  };
}

let entries: Game[];
let fetchMock: ReturnType<typeof vi.fn>;
let resize: ResizeObserverCallback;
beforeEach(() => {
  entries = [game(1, "泰拉瑞亚", "探索 / 建造"), game(2, "Terraria", "探索")];
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: ResizeObserverCallback) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    let payload: unknown;
    if (path === "/me") payload = { id: "user", username: "tester", settings: { ai_context_consent: false, default_retention: "session" } };
    else if (path === "/capabilities") payload = { mode: "demo", modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } };
    else if (path === "/library") {
      const cursor = Number(url.searchParams.get("cursor") || 0);
      payload = { items: entries.slice(cursor, cursor + 200), next_cursor: cursor + 200 < entries.length ? String(cursor + 200) : null, total: entries.length };
    } else if (path === "/suggested-queue") payload = { items: [] };
    else throw new Error("Unexpected search request: " + path);
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
});

async function start() {
  render(<App />);
  await screen.findByRole("button", { name: /泰拉瑞亚/ });
  const input = screen.getByRole("textbox", { name: "搜索全部游戏" }) as HTMLInputElement;
  input.focus();
  return input;
}

function type(input: HTMLInputElement, value: string, composing?: boolean) {
  input.value = value;
  input.setSelectionRange(value.length, value.length);
  fireEvent.input(input, { inputType: composing ? "insertCompositionText" : "insertText", isComposing: composing });
}

it("英文连续输入不替换搜索框，保持焦点与选区", async () => {
  const input = await start();
  for (const value of ["T", "Te", "Terr"]) {
    type(input, value);
    expect(input.isConnected).toBe(true);
    expect(screen.getByRole("textbox", { name: "搜索全部游戏" })).toBe(input);
    expect(input).toHaveFocus();
    expect(input.selectionStart).toBe(value.length);
  }
  expect(screen.queryByRole("button", { name: /泰拉瑞亚/ })).toBeNull();
  expect(screen.getByRole("button", { name: /Terraria/ })).toBeInTheDocument();
  input.setSelectionRange(1, 3);
  fireEvent.input(input);
  expect(input.selectionStart).toBe(1);
  expect(input.selectionEnd).toBe(3);
});

it.each(["before", "after"])("中文组词不筛选临时拼音，最终 input 在 compositionend %s 时都可提交", async (order) => {
  const input = await start();
  fireEvent.compositionStart(input);
  // Some IMEs omit isComposing on input; compositionstart still protects them.
  for (const value of ["t", "tai", "taila"]) {
    type(input, value, false);
    expect(input.isConnected).toBe(true);
    expect(input).toHaveFocus();
    expect(screen.getByRole("button", { name: /泰拉瑞亚/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Terraria/ })).toBeInTheDocument();
  }
  fireEvent.keyDown(input, { key: "Enter", code: "Enter", isComposing: true, keyCode: 229 });
  input.value = "泰拉";
  if (order === "before") fireEvent.input(input, { isComposing: false });
  fireEvent.compositionEnd(input, { data: "泰拉" });
  const grid = document.querySelector(".el-grid");
  if (order === "after") fireEvent.input(input, { isComposing: false });
  expect(document.querySelector(".el-grid")).toBe(grid);
  expect(screen.getByRole("textbox", { name: "搜索全部游戏" })).toBe(input);
  expect(input).toHaveValue("泰拉");
  expect(input).toHaveFocus();
  expect(screen.getByRole("button", { name: /泰拉瑞亚/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Terraria/ })).toBeNull();
});

it("输入法仅提供 isComposing 时仍保留组词，调整宽度不打断输入", async () => {
  const input = await start();
  type(input, "taila", true);
  resize([{ contentRect: { width: 390 } } as ResizeObserverEntry], {} as ResizeObserver);
  expect(screen.getByRole("textbox", { name: "搜索全部游戏" })).toBe(input);
  expect(input).toHaveValue("taila");
  expect(input).toHaveFocus();
  input.value = "泰拉";
  fireEvent.compositionEnd(input, { data: "泰拉" });
  expect(screen.getByRole("button", { name: /泰拉瑞亚/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Terraria/ })).toBeNull();
});

it("中文粘贴、标签搜索、删除和清空即时更新结果", async () => {
  const input = await start();
  input.value = "建造";
  fireEvent.input(input, { inputType: "insertFromPaste" });
  expect(screen.getByRole("button", { name: /泰拉瑞亚/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Terraria/ })).toBeNull();
  type(input, "不存在的游戏");
  expect(screen.getByText("没有匹配的游戏。可以调整搜索，或添加游戏。")).toBeInTheDocument();
  input.value = "";
  fireEvent.input(input, { inputType: "deleteContentBackward" });
  expect(screen.getByRole("button", { name: /泰拉瑞亚/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Terraria/ })).toBeInTheDocument();
  expect(input).toHaveFocus();
  expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("/library?"))).toHaveLength(1);
});

it.each(["cancel", "blur"])("输入法 %s 后仍可继续英文输入，不会抢回焦点", async (action) => {
  const input = await start();
  fireEvent.compositionStart(input);
  type(input, "taila", true);
  if (action === "cancel") {
    input.value = "";
    fireEvent.compositionEnd(input, { data: "" });
  } else {
    input.value = "泰拉";
    const sort = screen.getByRole("combobox", { name: "排列方式" });
    sort.focus();
    expect(sort).toHaveFocus();
  }
  input.focus();
  type(input, "Terr");
  expect(input).toHaveFocus();
  expect(screen.getByRole("button", { name: /Terraria/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /泰拉瑞亚/ })).toBeNull();
});

it("搜索覆盖未展开及下一页数据，切换排序不替换搜索框", async () => {
  entries.push(...Array.from({ length: 198 }, (_, index) => game(index + 3, `Library item ${index}`)), game(201, "末页中文游戏"));
  const input = await start();
  expect(screen.queryByRole("button", { name: /末页中文游戏/ })).toBeNull();
  type(input, "末页中文");
  expect(screen.getByRole("button", { name: /末页中文游戏/ })).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "排列方式" }), { target: { value: "name" } });
  expect(screen.getByRole("textbox", { name: "搜索全部游戏" })).toBe(input);
  expect(input).toHaveValue("末页中文");
  expect(screen.getByRole("button", { name: /末页中文游戏/ })).toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("/library?"))).toHaveLength(2);
});
