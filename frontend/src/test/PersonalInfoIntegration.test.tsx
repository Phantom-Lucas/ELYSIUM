import { expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

it("接入画像提供方后读取真实条目，保存、编辑后审核和撤销均使用服务端版本", async () => {
  const itemId = "11111111-1111-4111-8111-111111111111";
  const proposalId = "22222222-2222-4222-8222-222222222222";
  const changeId = "33333333-3333-4333-8333-333333333333";
  let value = "服务端偏好", revision = 3, pending = true, undone = false;
  let proposed = "新的服务端偏好", proposalRevision = 1;
  let policy = { category: "*", mode: "manual", revision: 7 };
  const calls: Array<{ path: string; method: string; body: Record<string, unknown> }> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
    const method = options?.method || "GET";
    const body = options?.body ? JSON.parse(options.body as string) : {};
    calls.push({ path, method, body });
    let payload: unknown;
    if (path === "/auth/csrf") payload = { csrf_token: "fixture-token" };
    else if (path === "/capabilities") payload = { mode: "demo", modules: { personal_info: { available: true }, recommendation: { available: false }, guide: { available: false } } };
    else if (path === "/me") payload = { id: "user", username: "demo", settings: { ai_context_consent: false, default_retention: "session" } };
    else if (path === "/library") payload = { items: [], next_cursor: null };
    else if (path === "/suggested-queue") payload = { items: [] };
    else if (path === "/personal-info/profile") payload = { availability: "available", revision, items: [{ item_id: itemId, category: "玩法偏好", value, locked: false, revision, scope: "global", updated_at: "2026-11-30T00:00:00Z" }] };
    else if (path === `/personal-info/items/${itemId}` && method === "PATCH") {
      expect(body.expected_revision).toBe(revision);
      value = body.value;
      revision++;
      payload = { status: "applied", revision, change_id: changeId };
    } else if (path === "/personal-info/proposals") payload = { items: pending ? [{
      proposal_id: proposalId, target: "global", base_revision: revision, proposal_revision: proposalRevision, status: "pending_review",
      operations: [{ operation_id: "44444444-4444-4444-8444-444444444444", op: "replace", item_id: itemId, category: "玩法偏好", before: value, after: proposed }], evidence_refs: [],
    }] : [], next_cursor: null };
    else if (path === `/personal-info/proposals/${proposalId}` && method === "PATCH") {
      expect(body.proposal_revision).toBe(1);
      proposed = body.operations[0].after;
      proposalRevision = 2;
      payload = { proposal_id: proposalId, status: "pending_review", proposal_revision: proposalRevision };
    } else if (path.endsWith("/review")) {
      expect(body).toEqual({ proposal_revision: 2, decision: "accept" });
      value = proposed;
      revision++;
      pending = false;
      payload = { proposal_id: proposalId, status: "applied", proposal_revision: proposalRevision };
    } else if (path === "/personal-info/policies") {
      if (method === "PATCH") {
        expect(body.expected_revision).toBe(7);
        policy = { category: body.category, mode: body.mode, revision: 8 };
        payload = policy;
      } else payload = { items: [policy] };
    } else if (path === "/personal-info/changes") payload = { items: [{ change_id: changeId, target: "global", label: "服务端修改记录", revision, undone, created_at: "2026-11-30T00:00:00Z" }], next_cursor: null };
    else if (path.endsWith("/undo")) {
      expect(body.expected_revision).toBe(revision);
      expect(body.scope).toBe("global");
      value = "服务端偏好";
      revision++;
      undone = true;
      payload = { status: "applied", revision };
    } else throw new Error("Unexpected request: " + method + " " + path);
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  }));
  render(<App />);
  await screen.findByRole("button", { name: "Max" });
  fireEvent.click(screen.getByRole("button", { name: "Max" }));
  await screen.findByText("服务端偏好");
  expect(screen.queryByText("喜欢探索隐藏区域和自由建造")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  fireEvent.input(screen.getByLabelText("内容"), { target: { value: "用户更新后的偏好" } });
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  await screen.findByText("个人记录已保存。");
  expect(screen.getByText("用户更新后的偏好")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "待审核修改 · 1" }));
  await screen.findByText("新的服务端偏好");
  fireEvent.click(screen.getByRole("button", { name: "编辑后接受" }));
  fireEvent.input(screen.getByLabelText("修改后内容"), { target: { value: "编辑后确认的偏好" } });
  fireEvent.click(screen.getByRole("button", { name: "保存并接受" }));
  await screen.findByText("修改已保存并接受。");
  expect(screen.queryByRole("button", { name: "接受修改" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "修改记录" }));
  await screen.findByText("服务端修改记录");
  fireEvent.click(screen.getByRole("button", { name: "撤销这次修改" }));
  await screen.findByText("修改已撤销。");
  expect(screen.getByText("整体画像 · 已撤销")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "整体画像" }));
  await screen.findByText("服务端偏好");
  fireEvent.click(screen.getByRole("button", { name: "管理设置" }));
  await waitFor(() => expect(screen.getByLabelText("管理模式")).toHaveValue("自己管理"));
  fireEvent.change(screen.getByLabelText("管理模式"), { target: { value: "AI 管理" } });
  await waitFor(() => expect(screen.getByLabelText("管理模式")).toHaveValue("AI 管理"));
  const mutations = calls.filter((call) => call.method === "PATCH" || call.path.endsWith("/review") || call.path.endsWith("/undo"));
  expect(mutations.map((call) => call.path)).toEqual([
    `/personal-info/items/${itemId}`, `/personal-info/proposals/${proposalId}`, `/personal-info/proposals/${proposalId}/review`, `/personal-info/changes/${changeId}/undo`, "/personal-info/policies",
  ]);
});
