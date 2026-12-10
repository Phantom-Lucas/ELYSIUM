import { beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import App from "../App";
import type { Game } from "../api/client";

let entry: Game;
let requests: ReturnType<typeof vi.fn>;
let rejectWrite: boolean;
let removed: boolean;
const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jB1kAAAAASUVORK5CYII=";
beforeEach(() => {
  rejectWrite = false;
  removed = false;
  entry = { id: "entry-1", game_ref: "ref-1", display_name: "我的游戏", platform: "manual", external_id: null,
    identity_status: "unmatched", ownership: "owned", hidden: false, archived: false, revision: 1,
    facts: [], platform_data: null, personal_info: { availability: "not_implemented" } };
  requests = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "");
    let payload: unknown;
    if (path === "/me") payload = { id: "u1", username: "demo", settings: {} };
    else if (path === "/capabilities") payload = { mode: "demo", modules: { personal_info: { available: false }, recommendation: { available: false }, guide: { available: false } } };
    else if (path === "/auth/csrf") payload = { csrf_token: "csrf-test" };
    else if (path === "/suggested-queue") payload = { items: [] };
    else if (path === "/library") payload = { items: removed ? [] : [entry], next_cursor: null };
    else if (path === "/library/entry-1" && options?.method === "DELETE") {
      if (rejectWrite) return new Response(JSON.stringify({ error: { code: "SAVE_FAILED", message: "保存失败，请重试" } }), { status: 503 });
      expect(url.searchParams.get("expected_revision")).toBe(String(entry.revision));
      expect(new Headers(options.headers).get("X-CSRF-Token")).toBe("csrf-test");
      removed = true;
      return new Response(null, { status: 204 });
    }
    else if (path === "/library/entry-1" && options?.method === "PATCH") {
      if (rejectWrite) return new Response(JSON.stringify({ error: { code: "SAVE_FAILED", message: "保存失败，请重试" } }), { status: 503 });
      const body = JSON.parse(String(options.body));
      expect(body.expected_revision).toBe(entry.revision);
      expect(new Headers(options.headers).get("X-CSRF-Token")).toBe("csrf-test");
      if ("background_image" in body) entry.facts = body.background_image ? [{ id: "f1", type: "user_background_image", value: body.background_image, source_kind: "user", source_url: null, fetched_at: "2026-12-01", availability: "available" }] : [];
      entry.revision++;
      payload = entry;
    } else throw new Error("Unexpected request: " + path);
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", requests);
});
async function detail() {
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /我的游戏，/ }));
  return screen.getByLabelText("上传封面与背景图");
}
function upload(field: HTMLElement) {
  const bytes = Uint8Array.from(atob(PNG), (char) => char.charCodeAt(0));
  fireEvent.change(field, { target: { files: [new File([bytes], "game.png", { type: "image/png" })] } });
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
}
it("移除原型页脚，并明确标出画像模块的预留状态", async () => {
  await detail();
  expect(screen.queryByText(/交互原型 · 所有游玩数据/)).toBeNull();
  expect(screen.getByText(/画像管理为预留模块/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "+ 添加记录" })).toHaveAttribute("title", expect.stringContaining("尚未接入"));
});
it("出库取消不写请求，确认后永久删除且没有回收与恢复入口", async () => {
  await detail();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "游戏出库" }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("永久删除"));
  expect(requests.mock.calls.some(([, options]) => ["PATCH", "DELETE"].includes(options?.method || ""))).toBe(false);
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "游戏出库" }));
  fireEvent.click(screen.getByRole("button", { name: "游戏出库" })); // Pending guard prevents duplicate deletion.
  await screen.findByText("游戏已出库，相关记录已永久删除。");
  expect(screen.queryByRole("button", { name: /我的游戏，/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "已出库游戏" })).toBeNull();
  expect(screen.queryByRole("button", { name: "恢复入库" })).toBeNull();
  expect(requests.mock.calls.filter(([, options]) => options?.method === "DELETE")).toHaveLength(1);
  cleanup();
  render(<App />);
  await screen.findByText("没有匹配的游戏。可以调整搜索，或添加游戏。");
  expect(screen.queryByRole("button", { name: /我的游戏，/ })).toBeNull();
});
it("上传失败保留表单和原图，可重试保存；刷新后仍使用图片，也能清除", async () => {
  const input = await detail();
  const tags = screen.getByRole("textbox", { name: "类型或玩法标签" });
  fireEvent.input(tags, { target: { value: "未保存的中文标签" } });
  rejectWrite = true;
  upload(input);
  await screen.findByText("保存失败，请重试");
  expect(document.querySelector('[data-extension="game-image"] [role="alert"]')).toHaveTextContent("保存失败，请重试");
  expect(screen.getByRole("textbox", { name: "类型或玩法标签" })).toBe(tags);
  expect(tags).toHaveValue("未保存的中文标签");
  expect(document.querySelector(".el-detail-art")).not.toHaveAttribute("src");
  rejectWrite = false;
  upload(input);
  await screen.findByText("游戏图片已保存。");
  expect(document.querySelector(".el-detail-art")).toHaveAttribute("src", "data:image/png;base64," + PNG);
  expect(document.querySelector(".el-detail-hero")).toHaveAttribute("data-custom-background", "true");
  expect(tags).toHaveValue("未保存的中文标签");
  cleanup();
  await detail(); // Mount a fresh controller; read the persisted fact from the service.
  expect(document.querySelector(".el-detail-art")).toHaveAttribute("src", "data:image/png;base64," + PNG);
  fireEvent.click(screen.getByRole("button", { name: "恢复默认图片" }));
  await screen.findByText("已恢复默认图片。");
  expect(document.querySelector(".el-detail-hero")).not.toHaveAttribute("data-custom-background");
  expect(entry.facts).toEqual([]);
});
it.each(["", "application/octet-stream", "image/jpg"])("按文件头识别图片，兼容文件类型信息为 %s", async (mime) => {
  const input = await detail();
  const bytes = Uint8Array.from(atob(PNG), (char) => char.charCodeAt(0));
  const file = new File([bytes], "游戏背景.png", { type: mime });
  fireEvent.change(input, { target: { files: [file] } });
  expect(screen.getByText(/已选择：游戏背景.png/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  expect(input).toBeDisabled();
  await screen.findByText("游戏图片已保存。");
  expect(document.querySelector('[data-extension="game-image"] [role="status"]')).toHaveTextContent("游戏图片已保存。");
  expect(entry.facts?.[0].value).toBe("data:image/png;base64," + PNG);
  expect(input).not.toBeDisabled();
});
it("文件输入的原生点击未被阻止，允许浏览器打开文件选择器", async () => {
  const input = await detail();
  expect(fireEvent.click(input)).toBe(true);
  expect(screen.getByLabelText("上传封面与背景图")).toBe(input);
});
it("出库写入失败保留详情，用户能重试", async () => {
  await detail();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  rejectWrite = true;
  fireEvent.click(screen.getByRole("button", { name: "游戏出库" }));
  await screen.findByText("保存失败，请重试");
  expect(screen.getByRole("button", { name: "游戏出库" })).toBeInTheDocument();
  expect(entry.archived).toBe(false);
  expect(removed).toBe(false);
});
it.each([[2150, "35.8"], [3582, "59.7"], [540, "9"], [0, "0"]])("%i 分钟在卡片、无障碍标签和详情中统一显示 %s 小时", async (minutes, expected) => {
  entry.platform_data = { name: entry.display_name, app_id: 1, playtime_minutes: Number(minutes), image_ref: null, fetched_at: "2026-12-01" };
  render(<App />);
  const card = await screen.findByRole("button", { name: `我的游戏，${expected} 小时` });
  expect(card.querySelector(".el-time")).toHaveTextContent(`${expected} 小时`);
  fireEvent.click(card);
  expect(screen.getByText(new RegExp(`游玩时长 ${expected} 小时`))).toBeInTheDocument();
  expect(entry.platform_data.playtime_minutes).toBe(minutes);
});
it("Steam 封面加载失败后用游戏名代替，再进详情和游戏库时保留占位", async () => {
  entry.platform = "steam";
  entry.external_id = "3527290";
  entry.platform_data = { name: entry.display_name, app_id: 3527290, playtime_minutes: 624, image_ref: null, fetched_at: "2026-12-01" };
  const { container } = render(<App />);
  const card = await screen.findByRole("button", { name: "我的游戏，10.4 小时" });
  fireEvent.error(within(card).getByRole("img", { name: entry.display_name }));
  expect(within(card).queryByRole("img")).not.toBeInTheDocument();
  expect(within(card).getByText(entry.display_name)).toHaveClass("el-fallback");
  expect(within(card).getByText("10.4 小时")).toBeInTheDocument();

  fireEvent.click(card);
  expect(container.querySelector(".el-detail-art.el-fallback")).toHaveTextContent(entry.display_name);
  fireEvent.click(screen.getByRole("button", { name: /返回游戏库/ }));
  const returned = screen.getByRole("button", { name: "我的游戏，10.4 小时" });
  expect(within(returned).queryByRole("img")).not.toBeInTheDocument();
  expect(within(returned).getByText(entry.display_name)).toHaveClass("el-fallback");
});
it("不支持的图片和超过大小限制的文件在请求前拒绝", async () => {
  const input = await detail();
  fireEvent.change(input, { target: { files: [new File(["<svg/>"], "unsafe.svg", { type: "image/svg+xml" })] } });
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  await screen.findByText("请选择 PNG、JPEG 或 WebP 图片。");
  fireEvent.change(screen.getByLabelText("上传封面与背景图"), { target: { files: [new File([new Uint8Array(5242881)], "large.png", { type: "image/png" })] } });
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  await screen.findByText("图片不能超过 5 MiB，请压缩后重新选择。");
  expect(requests.mock.calls.some(([, options]) => options?.method === "PATCH")).toBe(false);
});
it("仅 input 事件也显示文件名，点击上传才发送请求", async () => {
  const input = await detail();
  const bytes = Uint8Array.from(atob(PNG), (char) => char.charCodeAt(0));
  fireEvent.input(input, { target: { files: [new File([bytes], "背景.png", { type: "image/png" })] } });
  expect(screen.getByText(/已选择：背景.png/)).toBeInTheDocument();
  expect(requests.mock.calls.some(([, options]) => options?.method === "PATCH")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  await screen.findByText("游戏图片已保存。");
});
it("选择事件被控件阻止冒泡时仍能识别文件并上传", async () => {
  const input = await detail();
  input.addEventListener("change", (event) => event.stopPropagation());
  upload(input);
  await screen.findByText("游戏图片已保存。");
});
it("没有选择事件时上传按钮直接读取控件文件；无文件时显示提示", async () => {
  const input = await detail();
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  expect(screen.getByRole("alert")).toHaveTextContent("请先选择图片文件。");
  const bytes = Uint8Array.from(atob(PNG), (char) => char.charCodeAt(0));
  Object.defineProperty(input, "files", { configurable: true, value: [new File([bytes], "no-event.png", { type: "image/png" })] });
  fireEvent.click(screen.getByRole("button", { name: "上传图片" }));
  await screen.findByText("游戏图片已保存。");
});
it("文件读取卡住时超时提示，并保留文件供重试", async () => {
  const input = await detail();
  const read = vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(() => {});
  vi.useFakeTimers();
  try {
    upload(input);
    expect(screen.getByRole("button", { name: "上传中…" })).toBeDisabled();
    await vi.advanceTimersByTimeAsync(15001);
    expect(screen.getByRole("alert")).toHaveTextContent("图片读取超时，请重新选择文件后重试。");
    expect(screen.getByRole("button", { name: "上传图片" })).not.toBeDisabled();
    expect((input as HTMLInputElement).files?.[0].name).toBe("game.png");
    expect(requests.mock.calls.some(([, options]) => options?.method === "PATCH")).toBe(false);
  } finally { read.mockRestore(); vi.useRealTimers(); }
});
it("请求卡住时中止上传并提示超时，重试按钮恢复可用", async () => {
  const input = await detail();
  const original = requests.getMockImplementation()!;
  requests.mockImplementation((url, options) => {
    if (options?.method !== "PATCH") return original(url, options);
    return new Promise<Response>((_resolve, reject) => {
      options.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    });
  });
  const read = vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(function (this: FileReader) {
    Object.defineProperty(this, "result", { value: "data:image/png;base64," + PNG });
    this.onload?.(new ProgressEvent("load") as ProgressEvent<FileReader>);
  });
  vi.useFakeTimers();
  try {
    upload(input);
    await vi.advanceTimersByTimeAsync(30001);
    expect(screen.getByRole("alert")).toHaveTextContent("图片上传超时，请点击“上传图片”重试。");
    expect(screen.getByRole("button", { name: "上传图片" })).not.toBeDisabled();
    expect((input as HTMLInputElement).files?.[0].name).toBe("game.png");
  } finally { read.mockRestore(); vi.useRealTimers(); }
});
