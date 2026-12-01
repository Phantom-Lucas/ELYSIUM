import { api, ApiError } from "../api/client";
import type { User } from "../api/client";
import { errorText } from "../utils";

/** Account privacy controls keep passwords and deletion status tokens in memory only. */
export function createPrivacyUI(root: HTMLElement, onDeleted: () => void, onError: (error: unknown) => void) {
  let owner: string | null = null;
  let section: HTMLElement | null = null;
  let deletionPanel: HTMLElement | null = null;
  let exportId: string | null = null;
  let deletion: { id: string; status_token: string } | null = null;
  let exporting = false, deleting = false, version = 0;
  const timers = new Set<ReturnType<typeof setTimeout>>();
  const requests = new Set<AbortController>();

  function reset() {
    version++;
    for (const timer of timers) clearTimeout(timer);
    timers.clear();
    for (const request of requests) request.abort();
    requests.clear();
    section?.remove(); deletionPanel?.remove();
    section = deletionPanel = null;
    owner = exportId = null;
    deletion = null;
    exporting = deleting = false;
  }
  async function request<T>(path: string, options: RequestInit = {}) {
    const controller = new AbortController();
    requests.add(controller);
    const timer = setTimeout(() => controller.abort(), 30000);
    try { return await api<T>(path, { ...options, signal: controller.signal }); }
    finally { clearTimeout(timer); requests.delete(controller); }
  }
  function later(callback: () => void) {
    const timer = setTimeout(() => { timers.delete(timer); callback(); }, 1000);
    timers.add(timer);
  }
  function status(element: HTMLElement | null, selector: string, message: string, error = false) {
    const field = element?.querySelector<HTMLElement>(selector);
    if (field) { field.textContent = message; field.setAttribute("role", error ? "alert" : "status"); }
  }
  function fail(error: unknown, selector: string) {
    status(section, selector, errorText(error), true);
    if (error instanceof ApiError && error.status === 401 && error.code !== "INVALID_CREDENTIALS") onError(error);
  }
  async function checkExport(token: number, attempt = 0) {
    const id = exportId;
    if (!id || token !== version) return;
    try {
      const result = await request<{ status: string; expires_at: string }>(`/me/exports/${encodeURIComponent(id)}`);
      if (token !== version) return;
      const refresh = section!.querySelector<HTMLButtonElement>("[data-privacy-refresh-export]")!;
      refresh.hidden = true;
      if (result.status === "succeeded") {
        const link = section!.querySelector<HTMLAnchorElement>("[data-privacy-download]")!;
        link.href = `/api/v1/me/exports/${encodeURIComponent(id)}?download=true`;
        link.hidden = false;
        status(section, "[data-export-status]", `导出已准备好，有效期至 ${new Date(result.expires_at).toLocaleString("zh-CN")}。`);
      } else if (result.status === "failed") {
        status(section, "[data-export-status]", "导出失败，请重新导出。", true);
      } else if (attempt < 60) {
        later(() => { void checkExport(token, attempt + 1); });
        return;
      } else {
        status(section, "[data-export-status]", "导出仍在处理中，可以稍后刷新状态。");
        refresh.hidden = false;
      }
    } catch (error) {
      if (token !== version) return;
      fail(error, "[data-export-status]");
      section?.querySelector<HTMLButtonElement>("[data-privacy-refresh-export]")?.removeAttribute("hidden");
    }
    if (token === version) {
      exporting = false;
      const button = section?.querySelector<HTMLButtonElement>("[data-privacy-export]");
      if (button) button.disabled = false;
    }
  }
  async function startExport() {
    if (exporting || deleting) return;
    const token = version;
    exporting = true;
    section!.querySelector<HTMLButtonElement>("[data-privacy-export]")!.disabled = true;
    section!.querySelector<HTMLElement>("[data-privacy-download]")!.hidden = true;
    section!.querySelector<HTMLElement>("[data-privacy-refresh-export]")!.hidden = true;
    status(section, "[data-export-status]", "正在准备导出…");
    try {
      const result = await request<{ id: string }>("/me/exports", { method: "POST" });
      if (token !== version) return;
      exportId = result.id;
      await checkExport(token);
    } catch (error) {
      if (token !== version) return;
      exporting = false;
      section!.querySelector<HTMLButtonElement>("[data-privacy-export]")!.disabled = false;
      fail(error, "[data-export-status]");
    }
  }
  async function checkDeletion(token: number, attempt = 0) {
    if (!deletion || token !== version) return;
    const refresh = deletionPanel!.querySelector<HTMLButtonElement>("button")!;
    refresh.disabled = true;
    try {
      const result = await request<{ status: string }>(`/me/deletion-status?job_id=${encodeURIComponent(deletion.id)}`, {
        headers: { Authorization: `Bearer ${deletion.status_token}` },
      });
      if (token !== version) return;
      if (result.status === "completed") {
        status(deletionPanel, "[data-deletion-status]", "账户删除已完成，在线个人数据已清除。");
        refresh.hidden = true;
        deletion = null;
      } else {
        status(deletionPanel, "[data-deletion-status]", result.status === "retrying"
          ? "清理暂未完成，系统将自动重试。账户已停用。" : "账户已停用，正在清理个人数据…");
        if (attempt < 60) { later(() => { void checkDeletion(token, attempt + 1); }); return; }
      }
    } catch (error) {
      if (token !== version) return;
      status(deletionPanel, "[data-deletion-status]", `账户删除已受理，状态查询失败：${errorText(error)}。可稍后刷新。`, true);
    }
    if (token === version) refresh.disabled = false;
  }
  async function deleteAccount(form: HTMLFormElement) {
    if (deleting) return;
    const password = form.elements.namedItem("password") as HTMLInputElement;
    const confirmed = form.elements.namedItem("confirm_delete") as HTMLInputElement;
    if (!password.value || !confirmed.checked) {
      status(section, "[data-delete-status]", "请输入当前密码并勾选删除确认。", true);
      return;
    }
    const token = version;
    deleting = true;
    const button = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    button.disabled = true;
    status(section, "[data-delete-status]", "正在提交账户删除…");
    try {
      const result = await request<{ id: string; status_token: string }>("/me", {
        method: "DELETE", body: JSON.stringify({ password: password.value }),
      });
      if (token !== version) return;
      password.value = "";
      deletion = result;
      deletionPanel = document.createElement("section");
      deletionPanel.className = "el-panel el-section";
      deletionPanel.dataset.extension = "deletion-status";
      deletionPanel.innerHTML = '<h2>账户删除状态</h2><p data-deletion-status role="status">账户已停用，正在清理个人数据…</p><p class="el-note">备份最多保留 30 天，恢复时会重新执行删除。</p><button type="button">刷新删除状态</button>';
      deletionPanel.querySelector("button")!.addEventListener("click", () => { void checkDeletion(version); });
      // Cancel export work without losing the deletion status capability.
      version++;
      for (const timer of timers) clearTimeout(timer);
      timers.clear();
      for (const pending of requests) pending.abort();
      requests.clear();
      onDeleted();
      void checkDeletion(version);
    } catch (error) {
      if (token !== version) return;
      fail(error, "[data-delete-status]");
      deleting = false;
      button.disabled = false;
    }
  }
  return {
    reset,
    render(user: User | null, visible: boolean) {
      if (user?.id !== owner && !(deletionPanel && !user)) { reset(); owner = user?.id ?? null; }
      if (user && visible) {
        if (!section) {
          section = document.createElement("section");
          section.className = "el-panel el-stack el-section";
          section.dataset.extension = "privacy";
          section.innerHTML = `<h2>隐私与账户数据</h2><p class="el-note">导出本人游戏库及已保存的数据。临时聊天正文不在导出范围；未接入的个人信息模块会在导出文件中注明。</p><div class="el-actions"><button type="button" data-privacy-export>导出个人数据</button><button type="button" data-privacy-refresh-export hidden>刷新导出状态</button><a data-privacy-download hidden>下载个人数据</a></div><p data-export-status role="status" aria-live="polite"></p><form><h3>删除账户</h3><p>删除将停用账户、撤销登录并停止相关任务，清除游戏库、个人记录和已保存会话，无法恢复。</p><label>当前账户密码<input name="password" type="password" autocomplete="current-password" maxlength="128" required></label><label class="el-row"><input name="confirm_delete" type="checkbox" required>我确认删除账户及个人数据，此操作无法恢复</label><button type="submit">删除我的账户</button><p data-delete-status role="status" aria-live="polite"></p></form>`;
          section.querySelector("[data-privacy-export]")!.addEventListener("click", () => { void startExport(); });
          section.querySelector("[data-privacy-refresh-export]")!.addEventListener("click", () => {
            if (!exporting) { exporting = true; section!.querySelector<HTMLButtonElement>("[data-privacy-export]")!.disabled = true; void checkExport(version); }
          });
          const form = section.querySelector("form")!;
          form.classList.add("el-stack");
          form.addEventListener("submit", (event) => { event.preventDefault(); void deleteAccount(form); });
          if (user.mode === "demo") {
            form.querySelectorAll<HTMLInputElement | HTMLButtonElement>("input, button").forEach((field) => { field.disabled = true; });
            status(section, "[data-delete-status]", "共享示例账户不可删除，请使用自己的个人账户。");
          }
        }
        root.querySelector(".el-main")?.append(section);
      } else {
        section?.querySelector("form")?.reset();
        section?.remove();
      }
      if (!user && deletionPanel) (root.querySelector(".el-auth") || root).append(deletionPanel);
    },
  };
}
