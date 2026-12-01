import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";
import type { Game } from "../api/client";

let entry: Game;
let requests: ReturnType<typeof vi.fn>;
let failure: "hide" | "export" | "delete" | null;
let mode: "real" | "demo";
let loggedIn: boolean;
let deletionStatus: string;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  failure = null; mode = "real"; loggedIn = true; deletionStatus = "completed";
  entry = { id: "entry-1", game_ref: "ref-1", display_name: "测试游戏", platform: "manual", external_id: null,
    identity_status: "unmatched", ownership: "owned", hidden: false, archived: false, revision: 3,
    facts: [], platform_data: null, personal_info: { availability: "not_implemented" } };
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/capabilities") return json({ mode: "unified", demo_available: true, modules: {
      personal_info: { available: false }, recommendation: { available: false }, guide: { available: false },
    } });
    if (path === "/auth/csrf") return json({ csrf_token: "privacy-csrf" });
    if (path === "/auth/logout") { loggedIn = false; return new Response(null, { status: 204 }); }
    if (path === "/auth/demo") { mode = "demo"; loggedIn = true; return json(person()); }
    if (path === "/me" && options?.method === "DELETE") {
      expect(JSON.parse(String(options.body))).toEqual({ password: "my-current-password" });
      expect(new Headers(options.headers).get("X-CSRF-Token")).toBe("privacy-csrf");
      if (failure === "delete") return json({ error: { code: "INVALID_CREDENTIALS", message: "密码不正确" } }, 401);
      loggedIn = false;
      return json({ id: "deletion-1", status: "queued", status_token: "private-status-capability" }, 202);
    }
    if (path === "/me") return loggedIn ? json(person()) : json({ error: { code: "UNAUTHENTICATED", message: "请先登录" } }, 401);
    if (path === "/library") return json({ items: !entry.hidden || url.searchParams.get("include_hidden") === "true" ? [entry] : [], next_cursor: null });
    if (path === "/suggested-queue") return json({ items: [] });
    if (path === "/library/entry-1" && options?.method === "PATCH") {
      if (failure === "hide") return json({ error: { code: "REVISION_CONFLICT", message: "记录已更新，请刷新后比较" } }, 409);
      const body = JSON.parse(String(options.body));
      expect(body.expected_revision).toBe(entry.revision);
      expect(new Headers(options.headers).get("X-CSRF-Token")).toBe("privacy-csrf");
      entry.hidden = body.hidden; entry.revision++;
      return json(entry);
    }
    if (path === "/me/exports") {
      if (failure === "export") return json({ error: { message: "导出服务暂不可用" } }, 503);
      return json({ id: "export-1", status: "queued" }, 202);
    }
    if (path === "/me/exports/export-1") return json({ status: "succeeded", expires_at: "2026-12-01T05:00:00Z" });
    if (path === "/me/deletion-status") {
      expect(url.searchParams.get("job_id")).toBe("deletion-1");
      expect(new Headers(options?.headers).get("Authorization")).toBe("Bearer private-status-capability");
      expect(url.search).not.toContain("private-status-capability");
      return json({ id: "deletion-1", status: deletionStatus });
    }
    throw new Error(`Unexpected request: ${options?.method || "GET"} ${path}`);
  });
  vi.stubGlobal("fetch", requests);
});
function person() {
  return { id: mode + "-user", username: "player", mode, settings: { ai_context_consent: false, default_retention: "session" } };
}
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });
async function settings() {
  window.history.replaceState(null, "", "/?page=settings");
  render(<App />);
  await screen.findByRole("button", { name: "导出个人数据" });
}
function confirmDeletion() {
  fireEvent.input(screen.getByLabelText("当前账户密码"), { target: { value: "my-current-password" } });
  fireEvent.click(screen.getByLabelText("我确认删除账户及个人数据，此操作无法恢复"));
}

it("隐藏游戏后默认列表移除，显示隐藏游戏可找回，取消隐藏持久保存且不调用出库", async () => {
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /测试游戏，/ }));
  fireEvent.click(screen.getByRole("button", { name: "隐藏游戏" }));
  await screen.findByText(/游戏已隐藏，资料已保留/);
  expect(screen.queryByRole("button", { name: /测试游戏，/ })).toBeNull();
  expect(entry.hidden).toBe(true);
  fireEvent.click(screen.getByLabelText("显示隐藏游戏"));
  await waitFor(() => expect(screen.getByLabelText("显示隐藏游戏")).not.toBeDisabled());
  fireEvent.click(await screen.findByRole("button", { name: /测试游戏，/ }));
  fireEvent.click(screen.getByRole("button", { name: "取消隐藏" }));
  await screen.findByText("已取消隐藏，游戏已回到默认游戏库。");
  expect(entry.hidden).toBe(false);
  expect(entry.revision).toBe(5);
  expect(requests.mock.calls.some(([, options]) => options?.method === "DELETE")).toBe(false);
  cleanup(); render(<App />);
  expect(await screen.findByRole("button", { name: /测试游戏，/ })).toBeInTheDocument();
  expect(screen.getByLabelText("显示隐藏游戏")).not.toBeChecked();
});

it("隐藏发生版本冲突时保留详情和原记录，可重试", async () => {
  failure = "hide";
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /测试游戏，/ }));
  fireEvent.click(screen.getByRole("button", { name: "隐藏游戏" }));
  await screen.findByText("记录已更新，请刷新后比较");
  expect(entry.hidden).toBe(false);
  expect(screen.getByRole("button", { name: "隐藏游戏" })).not.toBeDisabled();
});

it("导出创建一次任务，查询完成后显示本人鉴权下载链接", async () => {
  await settings();
  const button = screen.getByRole("button", { name: "导出个人数据" });
  fireEvent.click(button); fireEvent.click(button);
  const link = await screen.findByRole("link", { name: "下载个人数据" });
  expect(link).toHaveAttribute("href", "/api/v1/me/exports/export-1?download=true");
  expect(requests.mock.calls.filter(([url]) => String(url).endsWith("/me/exports"))).toHaveLength(1);
  expect(screen.getByText(/临时聊天正文不在导出范围/)).toBeInTheDocument();
});

it("导出失败给出错误并恢复按钮，可以重试", async () => {
  failure = "export";
  await settings();
  fireEvent.click(screen.getByRole("button", { name: "导出个人数据" }));
  await screen.findByText("导出服务暂不可用");
  expect(screen.getByRole("button", { name: "导出个人数据" })).not.toBeDisabled();
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "导出个人数据" }));
  expect(await screen.findByRole("link", { name: "下载个人数据" })).toBeInTheDocument();
});

it("导出任务处理中持续查询，完成前不显示下载入口", async () => {
  let polls = 0;
  const original = requests.getMockImplementation()!;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).endsWith("/me/exports/export-1")
    ? Promise.resolve(json({ status: ++polls === 1 ? "queued" : "succeeded", expires_at: "2026-12-01T05:00:00Z" })) : original(input, options));
  await settings();
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "导出个人数据" })); });
  expect(screen.queryByRole("link", { name: "下载个人数据" })).toBeNull();
  expect(screen.getByRole("button", { name: "导出个人数据" })).toBeDisabled();
  await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
  expect(screen.getByRole("link", { name: "下载个人数据" })).toBeInTheDocument();
});

it("删除需要密码和明确确认，受理后回到登录页并用独立凭证查询完成状态", async () => {
  await settings();
  const form = screen.getByRole("button", { name: "删除我的账户" }).closest("form")!;
  fireEvent.submit(form);
  expect(requests.mock.calls.some(([, options]) => options?.method === "DELETE")).toBe(false);
  confirmDeletion();
  fireEvent.submit(form); fireEvent.submit(form);
  await screen.findByText("账户删除已完成，在线个人数据已清除。");
  expect(screen.getByRole("button", { name: "直接体验示例游戏库" })).toBeInTheDocument();
  expect(screen.queryByLabelText("当前账户密码")).toBeNull();
  expect(requests.mock.calls.filter(([, options]) => options?.method === "DELETE")).toHaveLength(1);
  expect(document.body.textContent).not.toContain("private-status-capability");
  expect(window.localStorage.length).toBe(0);
});

it("错误密码保留删除表单并允许重试", async () => {
  failure = "delete";
  await settings(); confirmDeletion();
  fireEvent.submit(screen.getByRole("button", { name: "删除我的账户" }).closest("form")!);
  await screen.findByText("密码不正确");
  expect(screen.getByRole("button", { name: "删除我的账户" })).not.toBeDisabled();
  expect(screen.getByLabelText("当前账户密码")).toHaveValue("my-current-password");
});

it("共享示例账户禁用账户删除", async () => {
  mode = "demo";
  await settings();
  expect(screen.getByRole("button", { name: "删除我的账户" })).toBeDisabled();
  expect(screen.getByText(/共享示例账户不可删除/)).toBeInTheDocument();
});

it("删除受理后状态查询失败仍保留处理凭证，能够刷新查到完成", async () => {
  const original = requests.getMockImplementation()!;
  let unavailable = true;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).includes("/me/deletion-status") && unavailable
    ? Promise.resolve(json({ error: { message: "状态服务暂不可用" } }, 503)) : original(input, options));
  await settings(); confirmDeletion();
  fireEvent.submit(screen.getByRole("button", { name: "删除我的账户" }).closest("form")!);
  await screen.findByText(/账户删除已受理，状态查询失败/);
  unavailable = false;
  fireEvent.click(screen.getByRole("button", { name: "刷新删除状态" }));
  await screen.findByText("账户删除已完成，在线个人数据已清除。");
});

it("退出或切换账号后丢弃旧导出的迟到结果", async () => {
  const original = requests.getMockImplementation()!;
  let finish!: (response: Response) => void;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).endsWith("/me/exports/export-1")
    ? new Promise<Response>((resolve) => { finish = resolve; }) : original(input, options));
  await settings();
  fireEvent.click(screen.getByRole("button", { name: "导出个人数据" }));
  await waitFor(() => expect(finish).toBeDefined());
  fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
  fireEvent.click(await screen.findByRole("button", { name: "直接体验示例游戏库" }));
  await screen.findByRole("button", { name: "导出个人数据" });
  await act(async () => { finish(json({ status: "succeeded", expires_at: "2026-12-01T05:00:00Z" })); });
  expect(screen.queryByRole("link", { name: "下载个人数据" })).toBeNull();
});
