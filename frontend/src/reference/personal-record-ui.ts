import type { ReferenceView } from "./view.js";

/** Extend the generated reference template without storing sample progress as fact. */
export function enhancePersonalRecords(root: HTMLElement, view: ReferenceView, available: boolean) {
  if (!available) return;
  if (view.state.page === "detail") {
    const target = view.state.game;
    const game = view.game(target);
    const panel = root.querySelector('.el-columns > .el-panel');
    if (game?.raw && panel && !panel.querySelector('[data-extension="record-shortcuts"]')) {
      const actions = document.createElement("div");
      actions.className = "el-actions";
      actions.dataset.extension = "record-shortcuts";
      for (const [label, category] of [["记录状态", "游玩状态"], ["记录章节", "当前章节"], ["记录进度", "当前进度"], ["记录目标", "当前目标"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "el-quiet cursor-interaction";
        button.textContent = label;
        button.dataset.action = "record-category";
        button.dataset.category = category;
        button.dataset.target = target;
        actions.append(button);
      }
      panel.querySelector(".el-row")?.after(actions);
    }
  }
  for (const form of root.querySelectorAll<HTMLFormElement>('form[data-form="item"]')) {
    const category = form.elements.namedItem("category") as HTMLInputElement;
    const text = form.elements.namedItem("text") as HTMLTextAreaElement;
    category.maxLength = 64;
    text.maxLength = 8000;
    if (form.dataset.id === "new" && view.state.edit?.category) category.value = view.state.edit.category;
    if (form.dataset.target !== "profile" && !form.querySelector('[data-extension="record-help"]')) {
      const note = document.createElement("p");
      note.dataset.extension = "record-help";
      note.className = "el-note";
      note.textContent = "状态可填：未开始、游玩中、已通关、已搁置／弃坑。章节、进度和目标可按自己的游戏经历记录；保存后不会被 Steam 同步覆盖。";
      form.prepend(note);
    }
  }
  const items = view.state.page === "detail" ? view.records[view.state.game] || [] : view.prefs;
  for (const item of items) {
    const button = [...root.querySelectorAll<HTMLElement>('[data-action="edit-item"]')].find((value) => value.dataset.id === item.id);
    const row = button?.closest(".el-item");
    if (!row || !item.updatedAt || row.querySelector('[data-extension="record-updated"]')) continue;
    const time = document.createElement("time");
    time.className = "el-small el-muted";
    time.dataset.extension = "record-updated";
    time.dateTime = item.updatedAt;
    time.textContent = ` · 更新于 ${new Date(item.updatedAt).toLocaleString("zh-CN")}`;
    row.append(time);
  }
}
