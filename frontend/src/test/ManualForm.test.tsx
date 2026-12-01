import { beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";
import type { Game } from "../api/client";

const original: Game = {
  id: "entry-1", game_ref: "ref-1", display_name: "测试现有游戏", platform: "manual",
  external_id: null, identity_status: "unresolved", ownership: "owned", hidden: false,
  archived: false, revision: 1, platform_data: null, personal_info: { availability: "not_implemented" },
};
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
let entries: Game[];
let create: (body: Record<string, unknown>) => Promise<Response>;
let fetchMock: ReturnType<typeof vi.fn>;
function created(body: Record<string, unknown>) {
  return { ...original, id: "entry-2", game_ref: "ref-2", display_name: body.display_name, ownership: body.ownership,
    facts: [{ id: "tags-2", type: "user_tags", value: body.tags, source_kind: "user", source_url: null, fetched_at: "2026-12-01T00:00:00Z", availability: "available" }] };
}
beforeEach(() => {
  entries = [original];
  create = async (body) => json(created(body), 201);
  fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    if (path === "/me") return json({ id: "user", username: "tester", settings: { ai_context_consent: false, default_retention: "session" } });
    if (path === "/capabilities") return json({ mode: "demo", modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } });
    if (path === "/auth/csrf") return json({ csrf_token: "fixture-token" });
    if (path === "/suggested-queue") return json({ items: [] });
    if (path === "/library" && options?.method === "POST") {
      const response = await create(JSON.parse(options.body as string));
      if (response.ok) entries.push(await response.clone().json());
      return response;
    }
    if (path === "/library") return json({ items: entries, next_cursor: null, total: entries.length });
    throw new Error("Unexpected form request: " + path);
  });
  vi.stubGlobal("fetch", fetchMock);
});

async function manual() {
  render(<App />);
  await screen.findByRole("button", { name: /测试现有游戏/ });
  fireEvent.click(screen.getByRole("button", { name: "导入或补录游戏" }));
  fireEvent.click(screen.getByRole("button", { name: /手动添加/ }));
}
function fill(record = "") {
  fireEvent.input(screen.getByLabelText("游戏名称"), { target: { value: "中文游戏 Terraria" } });
  fireEvent.input(screen.getByLabelText("类型与玩法标签"), { target: { value: "探索 / 建造" } });
  fireEvent.input(screen.getByLabelText("游玩时长 · 可留空"), { target: { value: "1.5" } });
  fireEvent.input(screen.getByLabelText("关于这款游戏的个人记录"), { target: { value: record } });
}
function values(record = "") {
  expect(screen.getByLabelText("游戏名称")).toHaveValue("中文游戏 Terraria");
  expect(screen.getByLabelText("类型与玩法标签")).toHaveValue("探索 / 建造");
  expect(screen.getByLabelText("游玩时长 · 可留空")).toHaveValue(1.5);
  expect(screen.getByLabelText("关于这款游戏的个人记录")).toHaveValue(record);
}
function posts() {
  return fetchMock.mock.calls.filter(([url, options]) => String(url).endsWith("/library") && options?.method === "POST");
}

it("普通输入框失焦触发 change 时，不清空任何字段，也不替换输入框", async () => {
  await manual();
  fill("第一行\n第二行");
  for (const label of ["游戏名称", "类型与玩法标签", "游玩时长 · 可留空", "关于这款游戏的个人记录"]) {
    const field = screen.getByLabelText(label);
    fireEvent.change(field);
    expect(screen.getByLabelText(label)).toBe(field);
    values("第一行\n第二行");
  }
});

it("改变拥有状态保留名称、标签、时长和个人记录", async () => {
  await manual();
  fill("准备挑战 Boss");
  const name = screen.getByLabelText("游戏名称");
  fireEvent.change(screen.getByLabelText("拥有状态"), { target: { value: "unknown" } });
  values("准备挑战 Boss");
  expect(screen.getByLabelText("游戏名称")).toBe(name);
  expect(screen.getByLabelText("拥有状态")).toHaveValue("unknown");
});

it.each(["游戏名称", "类型与玩法标签", "关于这款游戏的个人记录"])("%s 中文组词期间不会被重绘或提交", async (label) => {
  await manual();
  fill();
  const field = screen.getByLabelText(label) as HTMLInputElement | HTMLTextAreaElement;
  field.focus();
  fireEvent.compositionStart(field);
  fireEvent.input(field, { target: { value: "zhongwen" }, isComposing: true });
  fireEvent.change(screen.getByLabelText("拥有状态"), { target: { value: "unknown" } });
  expect(screen.getByLabelText(label)).toBe(field);
  expect(field).toHaveFocus();
  expect(field).toHaveValue("zhongwen");
  fireEvent.submit(field.closest("form")!);
  await act(async () => {});
  expect(posts()).toHaveLength(0);
  field.value = "中文内容";
  fireEvent.compositionEnd(field, { data: "中文内容" });
  fireEvent.input(field, { isComposing: false });
  expect(field).toHaveValue("中文内容");
});

it("个人记录模块未接入时说明原因，不创建游戏且保留全部输入", async () => {
  await manual();
  fill("111");
  fireEvent.submit(screen.getByLabelText("游戏名称").closest("form")!);
  await screen.findByText(/画像模块尚未接入，个人记录暂不能保存/);
  values("111");
  expect(posts()).toHaveLength(0);
  expect(screen.getByRole("button", { name: "添加游戏" })).toBeEnabled();
});

it("服务请求失败时显示错误并保留输入，可直接重试", async () => {
  create = async () => { throw new TypeError("Network failure"); };
  await manual();
  fill();
  fireEvent.submit(screen.getByLabelText("游戏名称").closest("form")!);
  await screen.findByText(/无法连接服务/);
  values();
  create = async (body) => json(created(body), 201);
  fireEvent.submit(screen.getByLabelText("游戏名称").closest("form")!);
  await screen.findByRole("heading", { name: "中文游戏 Terraria" });
  expect(posts()).toHaveLength(2);
});

it("连续提交只创建一次，保留选中的拥有状态，成功后进入详情", async () => {
  let finish!: (response: Response) => void;
  let submitted!: Record<string, unknown>;
  create = (body) => { submitted = body; return new Promise((resolve) => { finish = resolve; }); };
  await manual();
  fill();
  fireEvent.change(screen.getByLabelText("拥有状态"), { target: { value: "unknown" } });
  const form = screen.getByLabelText("游戏名称").closest("form")!;
  act(() => form.requestSubmit());
  await waitFor(() => expect(posts()).toHaveLength(1));
  fireEvent.submit(form);
  expect(screen.getByRole("button", { name: "添加中…" })).toBeDisabled();
  expect(submitted).toMatchObject({ display_name: "中文游戏 Terraria", ownership: "unknown", tags: "探索 / 建造", manual_playtime_minutes: 90 });
  await act(async () => finish(json(created(submitted), 201)));
  await screen.findByRole("heading", { name: "中文游戏 Terraria" });
  expect(posts()).toHaveLength(1);
});

it("游戏资料补充框失焦时也保留标签和说明", async () => {
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /测试现有游戏/ }));
  const tags = screen.getByLabelText("类型或玩法标签");
  const note = screen.getByLabelText("补充说明");
  fireEvent.input(tags, { target: { value: "中文标签" } });
  fireEvent.input(note, { target: { value: "中文说明\n第二行" } });
  fireEvent.change(tags);
  fireEvent.change(note);
  expect(screen.getByLabelText("类型或玩法标签")).toBe(tags);
  expect(tags).toHaveValue("中文标签");
  expect(note).toHaveValue("中文说明\n第二行");
});
