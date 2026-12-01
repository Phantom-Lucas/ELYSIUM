import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

let configured: boolean, linked: boolean, failure: boolean, userKey: boolean, saveFailure: boolean;
let requests: ReturnType<typeof vi.fn>;
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
beforeEach(() => {
  configured = true; linked = true; failure = false; userKey = false; saveFailure = false;
  window.history.replaceState(null, "", "/?page=import&steam=linked");
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/capabilities") return json({ mode: "real", steam_configured: configured, modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } });
    if (path === "/me") return json({ id: "real-user", username: "real_player", settings: {} });
    if (path === "/library") return json({ items: [], next_cursor: null });
    if (path === "/suggested-queue") return json({ items: [] });
    if (path === "/auth/csrf") return json({ csrf_token: "steam-fixture" });
    const keyStatus = () => ({ api_key_configured: userKey || configured, api_key_source: userKey ? "user" : configured ? "server" : null, api_key_updated_at: userKey ? "2026-12-01T10:00:00Z" : null });
    if (path === "/integrations/steam") return json({ linked, steam_id: linked ? "76561198000000000" : null, latest_import: null, last_success_at: null, ...keyStatus() });
    if (path === "/integrations/steam/api-key") {
      if (options?.method === "PUT") {
        if (saveFailure) return json({ error: { code: "SAVE_FAILED", message: "暂时无法保存，请重试" } }, 503);
        userKey = true;
        return json(keyStatus());
      }
      if (options?.method === "DELETE") { userKey = false; return new Response(null, { status: 204 }); }
    }
    if (path === "/integrations/steam/link") return json({ redirect_url: "https://steamcommunity.com/openid/login?openid.mode=checkid_setup" });
    if (path === "/integrations/steam/previews") {
      if (failure) return json({ error: { code: "STEAM_KEY_REJECTED", message: "Steam 拒绝了 API Key，请在下方检查或重新填写。" } }, 503);
      return json({ id: "preview-real", steam_id: "76561198000000000", expires_at: "2099-01-01T00:00:00Z", items: [{ app_id: 620, name: "Portal 2", playtime_minutes: 90, already_imported: false }] });
    }
    if (path === "/integrations/steam/imports") {
      expect(url.searchParams.get("scenario")).toBe("public");
      expect(new Headers(options?.headers).get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
      return json({ id: "real-import", status: "queued", counts: {}, error_code: null }, 202);
    }
    if (path === "/integrations/steam/imports/real-import") return json({ id: "real-import", status: failure ? "failed" : "succeeded", counts: { added: 1, updated: 0, unchanged: 0 }, error_code: failure ? "STEAM_KEY_REJECTED" : null });
    throw new Error("Unexpected real-mode request: " + path);
  });
  vi.stubGlobal("fetch", requests);
});
afterEach(() => { window.history.replaceState(null, "", "/"); vi.unstubAllGlobals(); });

it("Steam 回调后进入真实导入页，使用真实导入接口并显示结果", async () => {
  render(<App />);
  const button = await screen.findByRole("button", { name: "导入 Steam 游戏库" });
  await waitFor(() => expect(button).not.toBeDisabled());
  expect(screen.getByText(/已关联 SteamID：76561198000000000/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "演示关联与导入" })).toBeNull();
  expect(screen.queryByRole("button", { name: "演示资料不可见" })).toBeNull();
  fireEvent.click(button);
  fireEvent.click(await screen.findByRole("checkbox", { name: /Portal 2/ }));
  fireEvent.click(screen.getByRole("button", { name: "确认导入（1）" }));
  await screen.findByText("导入完成：新增 1，更新 0，未变更 0");
});
it("未配置 Key 时显示真实原因并阻止导入，不切换为示例", async () => {
  configured = false;
  render(<App />);
  const button = await screen.findByRole("button", { name: "导入 Steam 游戏库" });
  expect(button).toBeDisabled();
  expect(await screen.findByText(/尚未配置 Steam Web API Key/)).toBeInTheDocument();
  expect(requests.mock.calls.some(([url]) => String(url).includes("/imports"))).toBe(false);
});
it("Key 被 Steam 拒绝时展示具体原因，保留原有游戏库", async () => {
  failure = true;
  render(<App />);
  const button = await screen.findByRole("button", { name: "导入 Steam 游戏库" });
  await waitFor(() => expect(button).not.toBeDisabled());
  fireEvent.click(button);
  await screen.findByText("Steam 拒绝了 API Key，请在下方检查或重新填写。");
});

const TEST_KEY = "0123456789ABCDEF0123456789ABCDEF";
const keyWrites = () => requests.mock.calls.filter(([url, options]) => String(url).endsWith("/integrations/steam/api-key") && options?.method === "PUT");
async function keyField() { return await screen.findByLabelText("填写或更换 API Key") as HTMLInputElement; }
function saveKey(field: HTMLInputElement) {
  fireEvent.input(field, { target: { value: TEST_KEY } });
  fireEvent.change(field, { target: { value: TEST_KEY } });
  fireEvent.submit(field.form!);
}

it("在页面保存 Key 后立即允许真实导入，不将 Key 写入浏览器存储", async () => {
  configured = false;
  const storage = vi.spyOn(Storage.prototype, "setItem");
  render(<App />);
  const field = await keyField();
  expect(field).toHaveAttribute("type", "password");
  expect(screen.getByRole("link", { name: /前往 Steam 官方申请 Key/ })).toHaveAttribute("href", "https://steamcommunity.com/dev/apikey");
  await waitFor(() => expect(screen.getByRole("button", { name: "导入 Steam 游戏库" })).toBeDisabled());
  saveKey(field);
  await screen.findByText(/Key 已保存，立即生效/);
  expect(field.value).toBe("");
  expect(JSON.parse(keyWrites()[0][1]!.body as string)).toEqual({ api_key: TEST_KEY });
  expect(new Headers(keyWrites()[0][1]!.headers).get("X-CSRF-Token")).toBeTruthy();
  expect(storage.mock.calls.some((call) => call.join("").includes(TEST_KEY))).toBe(false);
  expect(screen.getByRole("button", { name: "清除我的 Key" })).not.toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "导入 Steam 游戏库" }));
  fireEvent.click(await screen.findByRole("checkbox", { name: /Portal 2/ }));
  fireEvent.click(screen.getByRole("button", { name: "确认导入（1）" }));
  await screen.findByText("导入完成：新增 1，更新 0，未变更 0");
  storage.mockRestore();
});

it("保存失败在表单附近显示原因，保留原输入和焦点并可以重试", async () => {
  configured = false; saveFailure = true;
  render(<App />);
  const field = await keyField();
  field.focus();
  saveKey(field);
  await waitFor(() => expect(field.form?.querySelector('[data-steam-key-notice]')).toHaveTextContent("暂时无法保存，请重试"));
  expect(await keyField()).toBe(field);
  expect(field.value).toBe(TEST_KEY);
  expect(document.activeElement).toBe(field);
  saveFailure = false;
  fireEvent.submit(field.form!);
  await screen.findByText(/Key 已保存，立即生效/);
  expect(keyWrites()).toHaveLength(2);
});

it("初始化状态查询与窗口重绘不替换 Key 输入框、不丢失输入", async () => {
  const original = requests.getMockImplementation()!;
  let finish!: (response: Response) => void;
  requests.mockImplementation((input: RequestInfo | URL, options?: RequestInit) => String(input).endsWith("/integrations/steam")
    ? new Promise<Response>((resolve) => { finish = resolve; }) : original(input, options));
  render(<App />);
  const field = await keyField();
  field.focus();
  fireEvent.input(field, { target: { value: TEST_KEY } });
  fireEvent.change(field);
  fireEvent(window, new Event("resize"));
  await waitFor(() => expect(finish).toBeDefined());
  finish(json({ linked: true, steam_id: "76561198000000000", api_key_configured: false, api_key_source: null }));
  await screen.findByText(/未配置：请先申请并保存 Key/);
  expect(await keyField()).toBe(field);
  expect(field.value).toBe(TEST_KEY);
  expect(document.activeElement).toBe(field);
});

it("Key 保存处理中按 Enter 不会重复请求", async () => {
  const original = requests.getMockImplementation()!;
  let finish!: () => void;
  requests.mockImplementation(async (input: RequestInfo | URL, options?: RequestInit) => {
    if (String(input).endsWith("/integrations/steam/api-key") && options?.method === "PUT")
      await new Promise<void>((resolve) => { finish = resolve; });
    return original(input, options);
  });
  render(<App />);
  const field = await keyField();
  saveKey(field);
  fireEvent.submit(field.form!);
  await waitFor(() => expect(keyWrites()).toHaveLength(1));
  expect(screen.getByRole("button", { name: "提交中…" })).toBeDisabled();
  finish();
  await screen.findByText(/Key 已保存，立即生效/);
  expect(keyWrites()).toHaveLength(1);
  expect(screen.getByRole("button", { name: "保存 Key" })).not.toBeDisabled();
});

it("清除本人 Key 需要确认，清除后自动使用站点 Key", async () => {
  userKey = true;
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  render(<App />);
  await screen.findByText(/已配置：使用你保存的 Key/);
  fireEvent.click(screen.getByRole("button", { name: "清除我的 Key" }));
  expect(requests.mock.calls.some(([, options]) => options?.method === "DELETE")).toBe(false);
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "清除我的 Key" }));
  await screen.findByText(/你的 Key 已清除/);
  expect(screen.getByText(/已配置：使用站点提供的 Key/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "清除我的 Key" })).toBeNull();
  expect(screen.getByRole("button", { name: "导入 Steam 游戏库" })).not.toBeDisabled();
  confirm.mockRestore();
});

it("重新进入页面读取配置状态，已保存 Key 的原文不回显", async () => {
  configured = false;
  const app = render(<App />);
  saveKey(await keyField());
  await screen.findByText(/Key 已保存，立即生效/);
  app.unmount();
  render(<App />);
  await screen.findByText(/已配置：使用你保存的 Key/);
  expect((await keyField()).value).toBe("");
  expect(screen.queryByText(TEST_KEY)).toBeNull();
});
it("未关联时跳转 Steam 官方 OpenID 页面，不创建示例关联", async () => {
  linked = false;
  const assign = vi.fn();
  vi.stubGlobal("location", { search: "?page=import", assign });
  render(<App />);
  await screen.findByRole("button", { name: "关联 Steam 账号" });
  await waitFor(() => expect(screen.getByRole("button", { name: "关联 Steam 账号" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "关联 Steam 账号" }));
  await waitFor(() => expect(assign).toHaveBeenCalledWith("https://steamcommunity.com/openid/login?openid.mode=checkid_setup"));
  expect(requests.mock.calls.some(([url]) => String(url).includes("/imports"))).toBe(false);
});
