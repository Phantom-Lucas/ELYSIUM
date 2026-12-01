import type { Capabilities, SteamState } from "../api/client";

export interface SteamKeyNotice { text: string; error?: boolean }

export function enhanceSteamUI(
  root: HTMLElement, capabilities: Capabilities | null, state: SteamState | null, loading: boolean,
  keyNotice: SteamKeyNotice | null = null, clearing = false, importResult = "",
) {
  const importPanel = root.querySelector('[data-action="simulate-import"]')?.closest("section");
  if (importPanel) {
    let result = importPanel.querySelector<HTMLElement>(".el-alert");
    if (importResult) {
      if (!result) { result = document.createElement("div"); result.className = "el-alert"; result.setAttribute("role", "status"); importPanel.append(result); }
      result.textContent = importResult;
    } else result?.remove();
  }
  // The public login page keeps both entry points on a unified site.
  if (capabilities?.mode === "unified") return;
  if (capabilities?.mode !== "real") return;
  root.querySelector('[data-action="demo"]')?.remove();
  root.querySelector('[data-action="private-import"]')?.remove();
  const button = root.querySelector<HTMLButtonElement>('[data-action="simulate-import"]');
  if (button) {
    const configured = state?.api_key_configured ?? capabilities.steam_configured;
    button.textContent = state?.linked ? "导入 Steam 游戏库" : "关联 Steam 账号";
    button.disabled = loading || !!state?.linked && !configured;
    const panel = button.closest("section")!;
    const intro = panel.querySelector(":scope > p.el-muted");
    if (intro) intro.textContent = "前往 Steam 官方页面确认身份，无需提供 Steam 密码。配置好 API Key 后即可读取可见的游戏库。";
    if (panel && !panel.querySelector('[data-extension="steam-status"]')) {
      const status = document.createElement("p");
      status.className = "el-note";
      status.dataset.extension = "steam-status";
      panel.append(status);
    }
    const status = panel?.querySelector('[data-extension="steam-status"]');
    if (status) status.textContent = loading ? "正在读取 Steam 关联状态…"
      : `${state?.linked ? `已关联 SteamID：${state.steam_id}。` : "尚未关联 Steam，点击按钮前往 Steam 官方页面确认身份。"}${configured ? "导入游戏名称、AppID、图标引用和累计时长；游戏详情须允许服务器访问。" : "尚未配置 Steam Web API Key，请在下方填写并保存。"}`;
    let result = panel.querySelector<HTMLElement>(".el-alert");
    if (importResult) {
      if (!result) {
        result = document.createElement("div");
        result.className = "el-alert";
        result.setAttribute("role", "status");
        panel.append(result);
      }
      result.textContent = importResult;
    } else result?.remove();
    let form = root.querySelector<HTMLFormElement>('form[data-form="steam-key"]');
    if (!form) {
      form = document.createElement("form");
      form.dataset.form = "steam-key";
      form.dataset.extension = "steam-key";
      form.className = "el-panel el-stack el-section";
      form.innerHTML = `<h2>Steam API Key</h2>
        <p class="el-note" data-steam-key-status></p>
        <p class="el-muted el-small"><a href="https://steamcommunity.com/dev/apikey" target="_blank" rel="noopener noreferrer">前往 Steam 官方申请 Key ↗</a>，按页面提示登录、登记域名并确认条款，再将 Key 粘贴到这里。</p>
        <label>填写或更换 API Key<input name="api_key" type="password" autocomplete="new-password" spellcheck="false" autocapitalize="none" minlength="16" maxlength="128" pattern="[A-Za-z0-9]{16,128}" placeholder="粘贴 Steam Web API Key" required></label>
        <div class="el-actions"><button type="submit" class="el-primary cursor-interaction">保存 Key</button><button type="button" class="el-quiet cursor-interaction" data-action="clear-steam-key">清除我的 Key</button></div>
        <p class="el-muted el-small">保存后立即生效，无需修改文件或重启。你的 Key 加密保存，仅用于你的 Steam 导入；已保存的内容不会回显。</p>
        <p data-steam-key-notice hidden></p>`;
      panel.after(form);
    }
    form.querySelector('[data-steam-key-status]')!.textContent = loading ? "正在读取 Key 配置状态…"
      : state?.api_key_source === "user" ? "已配置：使用你保存的 Key。需要更换时重新填写即可。"
      : configured ? "已配置：使用站点提供的 Key，你可以直接关联并导入，无需另行申请。"
      : "未配置：请先申请并保存 Key，再导入游戏库。";
    const clear = form.querySelector<HTMLButtonElement>('[data-action="clear-steam-key"]')!;
    clear.hidden = state?.api_key_source !== "user";
    clear.disabled = clearing || form.getAttribute("aria-busy") === "true";
    clear.textContent = clearing ? "清除中…" : "清除我的 Key";
    const notice = form.querySelector<HTMLElement>('[data-steam-key-notice]')!;
    notice.hidden = !keyNotice;
    notice.className = keyNotice?.error ? "el-alert" : "el-note";
    notice.setAttribute("role", keyNotice?.error ? "alert" : "status");
    notice.textContent = keyNotice?.text || "";
    const save = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    if (form.getAttribute("aria-busy") !== "true") save.disabled = clearing;
  }
  const source = root.querySelector(".el-detail-hero p.el-muted span");
  if (source?.textContent?.includes("Steam 示例数据")) source.textContent = "· Steam 数据";
  for (const source of root.querySelectorAll(".el-item .el-small.el-muted"))
    if (source.textContent === "商店资料示例") source.textContent = "补充资料";
}
