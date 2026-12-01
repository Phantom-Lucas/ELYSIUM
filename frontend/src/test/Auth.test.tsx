import { beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

const user = { id: "auth-user", username: "auth_player", settings: { ai_context_consent: false, default_retention: "session" } };
const capabilities = { mode: "demo", modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } };
let submitResponse: () => Promise<Response>;
let meResponse: () => Promise<Response>;
let fetchMock: ReturnType<typeof vi.fn>;
let authenticated: boolean;
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
const failure = (message: string, status = 401) => json({ error: { code: status === 401 ? "INVALID_CREDENTIALS" : "VALIDATION_ERROR", message } }, status);

beforeEach(() => {
  authenticated = false;
  meResponse = async () => failure("请先登录");
  submitResponse = async () => failure("用户名或密码不正确");
  fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    if (path === "/capabilities") return json(capabilities);
    if (path === "/me") return meResponse();
    if (path === "/auth/csrf") return json({ csrf_token: "auth-fixture-token" });
    if (path === "/auth/login" || path === "/auth/register") {
      const result = await submitResponse();
      if (result.ok) authenticated = true;
      return result;
    }
    if (path === "/auth/logout") { authenticated = false; return new Response(null, { status: 204 }); }
    if (path === "/library") {
      expect(authenticated).toBe(true);
      return json({ items: [], total: 0, next_cursor: null, stats: { games: 0, playtime_minutes: 0 } });
    }
    if (path === "/suggested-queue") return json({ items: [] });
    throw new Error("Unexpected auth verification request: " + options?.method + " " + path);
  });
  vi.stubGlobal("fetch", fetchMock);
});

async function loginPage() {
  render(<App />);
  await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/me"))).toBe(true));
  // Let the initial anonymous-session check finish before ordinary form tests.
  await act(async () => {});
}

function fill(password = "valid-password-2026") {
  fireEvent.input(screen.getByLabelText("用户名"), { target: { value: "auth_player" } });
  fireEvent.input(screen.getByLabelText("密码"), { target: { value: password } });
}

function submitAsNativeForm() {
  const form = screen.getByLabelText("密码").closest("form")!;
  let submitted: Event | undefined;
  form.addEventListener("submit", (event) => { submitted = event; }, { once: true });
  // Enter uses the browser's native submit event. requestSubmit exercises that
  // public form path without calling the controller's handler directly.
  act(() => form.requestSubmit());
  expect(submitted?.defaultPrevented).toBe(true);
}

it("原生表单提交登录失败后显示错误，并保留用户名与密码", async () => {
  await loginPage();
  fill();
  submitAsNativeForm();
  expect(await screen.findByRole("alert")).toHaveTextContent("用户名或密码不正确");
  expect(screen.getByLabelText("用户名")).toHaveValue("auth_player");
  expect(screen.getByLabelText("密码")).toHaveValue("valid-password-2026");
  expect(screen.getByLabelText("密码").closest("form")!.querySelector('button[type="submit"]')).toBeEnabled();
});

it("注册确认密码不一致时提示原因，保留全部字段且不请求注册", async () => {
  await loginPage();
  fireEvent.click(screen.getByRole("button", { name: "注册" }));
  fill();
  fireEvent.input(screen.getByLabelText("确认密码"), { target: { value: "another-password" } });
  submitAsNativeForm();
  expect(await screen.findByRole("alert")).toHaveTextContent("两次密码输入不一致");
  expect(screen.getByLabelText("密码")).toHaveValue("valid-password-2026");
  expect(screen.getByLabelText("确认密码")).toHaveValue("another-password");
  expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/auth/register"))).toBe(false);
});

it("服务端注册失败后仍停留在注册页，错误可见且可修改后重试", async () => {
  submitResponse = async () => failure("该用户名已被使用", 409);
  await loginPage();
  fireEvent.click(screen.getByRole("button", { name: "注册" }));
  fill();
  fireEvent.input(screen.getByLabelText("确认密码"), { target: { value: "valid-password-2026" } });
  submitAsNativeForm();
  expect(await screen.findByRole("alert")).toHaveTextContent("该用户名已被使用");
  expect(screen.getByRole("heading", { name: "创建你的账户" })).toBeInTheDocument();
  expect(screen.getByLabelText("用户名")).toHaveValue("auth_player");
  expect(screen.getByLabelText("密码")).toHaveValue("valid-password-2026");
  expect(screen.getByLabelText("确认密码")).toHaveValue("valid-password-2026");
});

it("请求期间重复提交只发送一次，成功进入游戏库，退出后不保留密码", async () => {
  let finish!: (value: Response) => void;
  submitResponse = () => new Promise((resolve) => { finish = resolve; });
  await loginPage();
  fill();
  submitAsNativeForm();
  await waitFor(() => expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/auth/login"))).toHaveLength(1));
  fireEvent.submit(screen.getByLabelText("密码").closest("form")!);
  expect(screen.getByRole("button", { name: "登录中…" })).toBeDisabled();
  await act(async () => finish(json(user)));
  await screen.findByRole("button", { name: "导入或补录游戏" });
  expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/auth/login"))).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
  await screen.findByRole("heading", { name: "欢迎回来" });
  expect(screen.getByLabelText("密码")).toHaveValue("");
  expect(screen.getByLabelText("用户名")).toHaveValue("");
});

it("注册成功自动进入本人游戏库", async () => {
  submitResponse = async () => json(user, 201);
  await loginPage();
  fireEvent.click(screen.getByRole("button", { name: "注册" }));
  fill();
  fireEvent.input(screen.getByLabelText("确认密码"), { target: { value: "valid-password-2026" } });
  submitAsNativeForm();
  await screen.findByRole("button", { name: "auth_player" });
  expect(screen.queryByLabelText("密码")).toBeNull();
});

it("首次会话检查延迟结束时不清除已经输入的内容", async () => {
  let finish!: (value: Response) => void;
  meResponse = () => new Promise((resolve) => { finish = resolve; });
  render(<App />);
  fill();
  await act(async () => finish(failure("请先登录")));
  expect(screen.getByLabelText("用户名")).toHaveValue("auth_player");
  expect(screen.getByLabelText("密码")).toHaveValue("valid-password-2026");
});

it("延迟返回的初始 401 不覆盖刚刚成功的登录", async () => {
  let finish!: (value: Response) => void;
  meResponse = () => new Promise((resolve) => { finish = resolve; });
  submitResponse = async () => json(user);
  render(<App />);
  fill();
  submitAsNativeForm();
  await screen.findByRole("button", { name: "导入或补录游戏" });
  await act(async () => finish(failure("请先登录")));
  expect(screen.getByRole("button", { name: "auth_player" })).toBeInTheDocument();
});

it("密码长度不符时提示约束且保留输入，不发送无效凭证", async () => {
  await loginPage();
  fill("123456");
  // Exercise the controller fallback too; browsers enforce minlength natively.
  fireEvent.submit(screen.getByLabelText("密码").closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("密码需要 10～128 位");
  expect(screen.getByLabelText("用户名")).toHaveValue("auth_player");
  expect(screen.getByLabelText("密码")).toHaveValue("123456");
  expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/auth/login"))).toBe(false);
});

it("网络断开时保留输入并显示错误，恢复后可原表单重试", async () => {
  submitResponse = async () => { throw new TypeError("Network failure"); };
  await loginPage();
  fill();
  submitAsNativeForm();
  expect(await screen.findByRole("alert")).toHaveTextContent("无法连接服务");
  expect(screen.getByLabelText("密码")).toHaveValue("valid-password-2026");
  submitResponse = async () => json(user);
  submitAsNativeForm();
  await screen.findByRole("button", { name: "auth_player" });
});
