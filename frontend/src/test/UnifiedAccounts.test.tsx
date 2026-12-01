import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

let account: "demo" | "real" | null;
let expired: boolean;
let requests: ReturnType<typeof vi.fn>;
const modules = { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } };
const site = { mode: "unified", demo_available: true, steam_configured: false, modules };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const person = () => ({ id: `${account}-id`, username: account === "demo" ? "demo" : "my_player", mode: account, settings: {} });

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  account = null; expired = false;
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/capabilities") return json(site);
    if (path === "/me") return account ? json(person()) : json({ error: { message: "请先登录" } }, 401);
    if (path === "/auth/csrf") return json({ csrf_token: "single-site-csrf" });
    if (path === "/auth/demo") { account = "demo"; return json(person()); }
    if (path === "/auth/login" || path === "/auth/register") { account = "real"; return json(person()); }
    if (path === "/auth/logout") { account = null; return new Response(null, { status: 204 }); }
    if (path === "/library") return json({ items: [{ id: `${account}-entry`, game_ref: `${account}-game`, display_name: account === "demo" ? "示例游戏" : "我的真实游戏", platform: "steam", external_id: "105600", identity_status: "resolved", ownership: "owned", revision: 1, hidden: false, archived: false, facts: [], platform_data: null }], next_cursor: null });
    if (path === "/suggested-queue") return json({ items: [] });
    if (path === "/integrations/steam") {
      if (expired) return json({ error: { code: "UNAUTHENTICATED", message: "登录已过期" } }, 401);
      return json({ linked: false, steam_id: null, last_success_at: null, latest_import: null, api_key_configured: false, api_key_source: null });
    }
    throw new Error("Unexpected unified-site request: " + options?.method + " " + path);
  });
  vi.stubGlobal("fetch", requests);
});
afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

it("同一登录页体验示例后可退出并登录个人账号，两个入口走不同 Steam 流程", async () => {
  render(<App />);
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "直接体验示例游戏库" }));
  await screen.findByRole("button", { name: /示例游戏/ });
  fireEvent.click(screen.getByRole("button", { name: "导入或补录游戏" }));
  expect(screen.getByRole("button", { name: "演示关联与导入" })).toBeInTheDocument();
  expect(screen.queryByLabelText("填写或更换 API Key")).toBeNull();
  fireEvent.click(document.querySelector<HTMLElement>('[data-action="logout"]')!);
  await screen.findByRole("button", { name: "直接体验示例游戏库" });
  fireEvent.input(screen.getByLabelText("用户名"), { target: { value: "my_player" } });
  fireEvent.input(screen.getByLabelText("密码"), { target: { value: "correct-horse-2026" } });
  fireEvent.submit(screen.getByLabelText("密码").closest("form")!);
  await screen.findByRole("button", { name: /我的真实游戏/ });
  expect(screen.queryByRole("button", { name: /示例游戏/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "导入或补录游戏" }));
  await screen.findByLabelText("填写或更换 API Key");
  expect(screen.getByRole("button", { name: "关联 Steam 账号" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "演示关联与导入" })).toBeNull();
  expect(window.location.pathname).toBe("/");
  expect(requests.mock.calls.every(([url]) => String(url).startsWith("/api/v1/"))).toBe(true);
});

it("统一站点刷新个人登录态后继续使用真实导入和 Key 配置", async () => {
  account = "real";
  window.history.replaceState(null, "", "/?page=import");
  render(<App />);
  await screen.findByLabelText("填写或更换 API Key");
  expect(screen.queryByRole("button", { name: "演示关联与导入" })).toBeNull();
  expect(requests.mock.calls.some(([url]) => String(url).endsWith("/integrations/steam"))).toBe(true);
});

it("个人会话过期回到同一登录页时仍能看到示例体验入口", async () => {
  account = "real"; expired = true;
  window.history.replaceState(null, "", "/?page=import");
  render(<App />);
  await screen.findByRole("button", { name: "直接体验示例游戏库" });
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("登录已过期"));
});

it("先点击示例、后返回站点能力查询时仍保持示例账号模式", async () => {
  const original = requests.getMockImplementation()!;
  let finish!: (response: Response) => void;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).endsWith("/capabilities")
    ? new Promise<Response>((resolve) => { finish = resolve; }) : original(input, options));
  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "直接体验示例游戏库" }));
  await waitFor(() => expect(account).toBe("demo"));
  finish(json(site));
  await screen.findByRole("button", { name: /示例游戏/ });
  fireEvent.click(screen.getByRole("button", { name: "导入或补录游戏" }));
  expect(screen.getByRole("button", { name: "演示关联与导入" })).toBeInTheDocument();
  expect(screen.queryByLabelText("填写或更换 API Key")).toBeNull();
});

it("切换到示例账号后，旧个人账号导入的迟到错误不会影响当前会话", async () => {
  account = "real";
  window.history.replaceState(null, "", "/?page=import");
  const original = requests.getMockImplementation()!;
  let finish!: (response: Response) => void;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input);
    if (path.endsWith("/integrations/steam") && account === "real") return Promise.resolve(json({ linked: true, steam_id: "76561198000000000", api_key_configured: true, api_key_source: "server" }));
    if (path.endsWith("/integrations/steam/previews")) return Promise.resolve(json({ id: "old-preview", items: [{ app_id: 620, name: "Portal 2", playtime_minutes: 1, already_imported: false }] }));
    if (path.includes("/imports?")) return Promise.resolve(json({ id: "old-personal-job", status: "queued" }, 202));
    if (path.endsWith("/imports/old-personal-job")) return new Promise<Response>((resolve) => { finish = resolve; });
    return original(input, options);
  });
  render(<App />);
  await waitFor(() => expect(screen.getByRole("button", { name: "导入 Steam 游戏库" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "导入 Steam 游戏库" }));
  fireEvent.click(await screen.findByRole("checkbox", { name: /Portal 2/ }));
  fireEvent.click(screen.getByRole("button", { name: "确认导入（1）" }));
  await waitFor(() => expect(finish).toBeDefined());
  fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
  fireEvent.click(await screen.findByRole("button", { name: "直接体验示例游戏库" }));
  await screen.findByRole("button", { name: "演示关联与导入" });
  await act(async () => { finish(json({ error: { code: "UNAUTHENTICATED", message: "旧任务已失效" } }, 401)); });
  expect(screen.getByRole("button", { name: "演示关联与导入" })).toBeInTheDocument();
  expect(screen.queryByText("旧任务已失效")).toBeNull();
});
