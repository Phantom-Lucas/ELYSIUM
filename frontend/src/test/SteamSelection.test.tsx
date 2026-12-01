import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
let requests: ReturnType<typeof vi.fn>;
let previewFailure: boolean, confirmFailure: boolean;
let games: { app_id: number; name: string; playtime_minutes: number; already_imported: boolean }[];
beforeEach(() => {
  previewFailure = false; confirmFailure = false;
  games = [
    { app_id: 620, name: "Portal 2", playtime_minutes: 90, already_imported: true },
    { app_id: 105600, name: "泰拉瑞亚 Terraria", playtime_minutes: 2150, already_imported: false },
    { app_id: 570, name: "Dota 2", playtime_minutes: 0, already_imported: false },
  ];
  window.history.replaceState(null, "", "/?page=import");
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    if (path === "/capabilities") return json({ mode: "unified", steam_configured: true, modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } });
    if (path === "/me") return json({ id: "selection-user", username: "player", mode: "real", settings: {} });
    if (path === "/auth/csrf") return json({ csrf_token: "selection-csrf" });
    if (path === "/library") return json({ items: [], next_cursor: null });
    if (path === "/suggested-queue") return json({ items: [] });
    if (path === "/integrations/steam") return json({ linked: true, steam_id: "76561198000000000", api_key_configured: true, api_key_source: "server" });
    if (path === "/integrations/steam/previews") return previewFailure
      ? json({ error: { code: "STEAM_TIMEOUT", message: "读取列表失败，请重试" } }, 503)
      : json({ id: "selection-preview", steam_id: "76561198000000000", expires_at: "2099-01-01T00:00:00Z", items: games });
    if (path === "/integrations/steam/imports") return confirmFailure
      ? json({ error: { code: "STEAM_PREVIEW_EXPIRED", message: "游戏列表已失效，请重新读取后选择。" } }, 410)
      : json({ id: "chosen-job", status: "queued", counts: {} }, 202);
    if (path === "/integrations/steam/imports/chosen-job") return json({ id: "chosen-job", status: "succeeded", counts: { added: 1, updated: 0, unchanged: 0 } });
    throw new Error("Unexpected selection request: " + options?.method + " " + path);
  });
  vi.stubGlobal("fetch", requests);
});
afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });
const importRequests = () => requests.mock.calls.filter(([url, options]) => new URL(String(url), "http://localhost").pathname.endsWith("/steam/imports") && options?.method === "POST");
async function openList() {
  render(<App />);
  await waitFor(() => expect(screen.getByRole("button", { name: "导入 Steam 游戏库" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "导入 Steam 游戏库" }));
  await screen.findByRole("checkbox", { name: /Portal 2/ });
}

it("读取后先勾选，确认时只提交所选 AppID，未勾选不会发起导入", async () => {
  await openList();
  expect(importRequests()).toHaveLength(0);
  expect(screen.getByRole("button", { name: "确认导入（0）" })).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox", { name: /泰拉瑞亚/ }));
  fireEvent.click(screen.getByRole("button", { name: "确认导入（1）" }));
  await screen.findByText("导入完成：新增 1，更新 0，未变更 0");
  expect(importRequests()).toHaveLength(1);
  expect(JSON.parse(importRequests()[0][1]!.body as string)).toEqual({ preview_id: "selection-preview", app_ids: [105600] });
});
it("中文组词、英文及 AppID 搜索保留原输入框，筛选不丢失勾选", async () => {
  await openList();
  fireEvent.click(screen.getByRole("checkbox", { name: /Portal 2/ }));
  const input = screen.getByLabelText("搜索待导入游戏");
  input.focus();
  fireEvent.compositionStart(input);
  fireEvent.input(input, { target: { value: "taila" }, isComposing: true });
  expect(screen.getAllByRole("checkbox")).toHaveLength(3);
  fireEvent.compositionEnd(input, { target: { value: "泰拉" } });
  expect(screen.getAllByRole("checkbox")).toHaveLength(1);
  expect(screen.getByLabelText("搜索待导入游戏")).toBe(input);
  expect(document.activeElement).toBe(input);
  fireEvent.input(input, { target: { value: "PORTAL" } });
  expect(screen.getByRole("checkbox", { name: /Portal 2/ })).toBeChecked();
  fireEvent.input(input, { target: { value: "105600" } });
  expect(screen.getByRole("checkbox", { name: /泰拉瑞亚.*35.8 小时/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "确认导入（1）" })).toBeInTheDocument();
});
it("支持全选筛选结果、只选未入库和取消全部", async () => {
  await openList();
  fireEvent.input(screen.getByLabelText("搜索待导入游戏"), { target: { value: "Portal" } });
  fireEvent.click(screen.getByRole("button", { name: "全选筛选结果" }));
  expect(screen.getByRole("button", { name: "确认导入（1）" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "只选未入库游戏" }));
  expect(screen.getByRole("checkbox", { name: /Portal/ })).not.toBeChecked();
  expect(screen.getByRole("button", { name: "确认导入（2）" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "取消全部" }));
  expect(screen.getByRole("button", { name: "确认导入（0）" })).toBeDisabled();
});
it("过期提交失败保留勾选并恢复按钮，重新读取清空旧选择", async () => {
  confirmFailure = true;
  await openList();
  fireEvent.click(screen.getByRole("checkbox", { name: /Portal/ }));
  fireEvent.click(screen.getByRole("button", { name: "确认导入（1）" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "确认导入（1）" })).not.toBeDisabled());
  expect(screen.getByRole("checkbox", { name: /Portal/ })).toBeChecked();
  expect(document.querySelector('[data-steam-selection-error]')).toHaveTextContent("游戏列表已失效");
  fireEvent.click(screen.getByRole("button", { name: "重新读取列表" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "确认导入（0）" })).toBeDisabled());
});
it("读取失败不导入任何游戏，并允许重新读取", async () => {
  previewFailure = true;
  render(<App />);
  await waitFor(() => expect(screen.getByRole("button", { name: "导入 Steam 游戏库" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "导入 Steam 游戏库" }));
  await screen.findByText("读取列表失败，请重试");
  expect(importRequests()).toHaveLength(0);
  previewFailure = false;
  fireEvent.click(screen.getByRole("button", { name: "重新读取列表" }));
  await screen.findByRole("checkbox", { name: /Portal/ });
});
it("大游戏库逐批显示，搜索可找到尚未显示的游戏，提交去重", async () => {
  games.push(...Array.from({ length: 140 }, (_, index) => ({ app_id: index + 1000, name: "Extra game " + index, playtime_minutes: 0, already_imported: false })));
  const original = requests.getMockImplementation()!;
  let finish!: (response: Response) => void;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).endsWith("/imports/chosen-job")
    ? new Promise<Response>((resolve) => { finish = resolve; }) : original(input, options));
  await openList();
  expect(screen.getAllByRole("checkbox")).toHaveLength(100);
  fireEvent.click(screen.getByRole("button", { name: "显示更多" }));
  expect(screen.getAllByRole("checkbox")).toHaveLength(143);
  fireEvent.input(screen.getByLabelText("搜索待导入游戏"), { target: { value: "Extra game 139" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /Extra game 139/ }));
  const button = screen.getByRole("button", { name: "确认导入（1）" });
  fireEvent.click(button); fireEvent.click(button);
  await waitFor(() => expect(finish).toBeDefined());
  expect(importRequests()).toHaveLength(1);
  expect(screen.getByRole("button", { name: "正在导入所选游戏…" })).toBeDisabled();
  await act(async () => { finish(json({ id: "chosen-job", status: "succeeded", counts: { added: 1, updated: 0, unchanged: 0 } })); });
  await screen.findByText("导入完成：新增 1，更新 0，未变更 0");
});
