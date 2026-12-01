import type { SteamPreview } from "../api/client";

export interface SteamSelectionState {
  preview: SteamPreview | null;
  selected: Set<number>;
  search: string;
  limit: number;
  loading: boolean;
  committing: boolean;
  error: string;
}
export function newSteamSelection(): SteamSelectionState {
  return { preview: null, selected: new Set(), search: "", limit: 100, loading: false, committing: false, error: "" };
}
export function filteredSteamGames(state: SteamSelectionState) {
  const query = state.search.trim().toLocaleLowerCase();
  return (state.preview?.items || []).filter(game => !query || game.name.toLocaleLowerCase().includes(query) || String(game.app_id).includes(query));
}
export function enhanceSteamSelection(root: HTMLElement, state: SteamSelectionState, demo = false) {
  const start = root.querySelector<HTMLButtonElement>('[data-action="simulate-import"]');
  if (!start) return;
  if (demo) { start.disabled = state.loading || state.committing; start.textContent = "演示关联与导入"; }
  if (state.loading || state.committing) start.disabled = true;
  if (state.loading) start.textContent = "正在读取游戏列表…";
  let panel = root.querySelector<HTMLElement>('[data-extension="steam-selection"]');
  if (!state.preview && !state.loading && !state.error) { panel?.remove(); return; }
  if (!panel) {
    panel = document.createElement("section");
    panel.className = "el-panel el-stack el-section";
    panel.dataset.extension = "steam-selection";
    panel.innerHTML = `<h2>选择要导入的游戏</h2>
      <p class="el-muted el-small">读取列表不会添加游戏。勾选后确认导入；已在库的游戏会更新平台资料。</p>
      <p data-steam-list-status role="status"></p>
      <label>搜索待导入游戏<input data-input="steam-search" placeholder="输入游戏名称或 AppID" autocomplete="off"></label>
      <div class="el-actions"><button type="button" data-action="steam-select-results">全选筛选结果</button><button type="button" data-action="steam-select-new">只选未入库游戏</button><button type="button" class="el-quiet" data-action="steam-select-none">取消全部</button></div>
      <div data-steam-game-list style="max-height:420px;overflow:auto"></div>
      <button type="button" class="el-quiet" data-action="steam-list-more">显示更多</button>
      <p data-steam-selection-error class="el-alert" role="alert" hidden></p>
      <div class="el-actions"><button type="button" class="el-primary" data-action="confirm-steam-import"></button><button type="button" class="el-quiet" data-action="steam-refresh-list">重新读取列表</button></div>`;
    start.closest("section")!.after(panel);
  }
  const games = filteredSteamGames(state);
  const status = panel.querySelector('[data-steam-list-status]')!;
  status.textContent = state.loading ? "正在读取 Steam 游戏列表，请稍候…" : `共 ${state.preview?.items.length || 0} 款，筛选结果 ${games.length} 款，已选择 ${state.selected.size} 款。`;
  const list = panel.querySelector<HTMLElement>('[data-steam-game-list]')!;
  const rowsKey = JSON.stringify([state.preview?.id, state.search, state.limit]);
  if (list.dataset.rowsKey !== rowsKey) {
    list.replaceChildren();
    for (const game of games.slice(0, state.limit)) {
      const label = document.createElement("label");
      label.className = "el-item el-row";
      label.style.flexDirection = "row";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.dataset.change = "steam-game";
      checkbox.dataset.appId = String(game.app_id);
      checkbox.style.cssText = "width:18px;min-height:18px;margin:0;padding:0;flex:0 0 auto";
      const text = document.createElement("span");
      text.textContent = `${game.name} · ${Math.round(game.playtime_minutes / 6) / 10} 小时${game.already_imported ? " · 已在库" : ""}`;
      label.append(checkbox, text);
      list.append(label);
    }
    if (!games.length && !state.loading) list.textContent = state.preview?.items.length ? "没有匹配的游戏。" : "Steam 返回的可见游戏库为空。";
    list.dataset.rowsKey = rowsKey;
  }
  for (const input of list.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')) {
    input.checked = state.selected.has(Number(input.dataset.appId));
    input.disabled = state.committing || state.loading;
  }
  for (const button of panel.querySelectorAll<HTMLButtonElement>('button[data-action^="steam-select-"]')) button.disabled = state.committing || state.loading || !state.preview;
  const confirm = panel.querySelector<HTMLButtonElement>('[data-action="confirm-steam-import"]')!;
  confirm.textContent = state.committing ? "正在导入所选游戏…" : `确认导入（${state.selected.size}）`;
  confirm.disabled = !state.selected.size || state.loading || state.committing;
  panel.querySelector<HTMLButtonElement>('[data-action="steam-refresh-list"]')!.disabled = state.loading || state.committing;
  const more = panel.querySelector<HTMLButtonElement>('[data-action="steam-list-more"]')!;
  more.hidden = games.length <= state.limit;
  more.disabled = state.loading || state.committing;
  const error = panel.querySelector<HTMLElement>('[data-steam-selection-error]')!;
  error.hidden = !state.error;
  error.textContent = state.error;
}
