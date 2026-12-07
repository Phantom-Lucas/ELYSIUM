import type { ReferenceView, ViewChat } from "./view.js";
import { personalValueText } from "./personal-info";

function personalAction(label: string, action: string) {
  const button = document.createElement("button");
  button.className = "el-quiet cursor-interaction";
  button.type = "button";
  button.textContent = label;
  button.dataset.action = action;
  return button;
}

export function renderConversationPersonalInfo(root: HTMLElement, chat: ViewChat) {
  root.querySelector(".el-chat-title")?.append(personalAction("画像设置", "personal-settings"));
  if (chat.type === "guide") {
    const label = root.querySelector('[data-change="use-record"]')?.closest("label");
    if (label) {
      const hint = document.createElement("p");
      hint.className = "el-small el-muted";
      hint.textContent = "启用后可继续使用已保存的进度和目标，新的明确进度按画像设置处理。";
      label.after(hint);
    }
  }
  const blocks = root.querySelector(".el-messages")?.children;
  for (const [index, message] of chat.messages.entries()) {
    for (const update of message.personalUpdates || []) {
      const line = document.createElement("p");
      line.className = "el-note el-small";
      const categories = update.categories.join("、");
      if (update.status === "pending_review") {
        line.textContent = `已生成「${categories}」的修改建议。`;
        line.append(personalAction("查看修改建议", "review"));
      } else if (update.status === "applied") {
        line.textContent = `已自动更新「${categories}」。`;
        line.append(personalAction("查看修改记录", "personal-history"));
      } else if (update.status === "conflict") {
        line.textContent = `「${categories}」存在锁定或记录冲突，请在画像中核对。`;
      } else {
        line.textContent = "画像更新暂未完成。";
      }
      blocks?.[index]?.append(line);
    }
  }
}

/** Extend the generated reference template without storing sample progress as fact. */
export function enhancePersonalRecords(root: HTMLElement, view: ReferenceView, available: boolean) {
  if (!available) return;
  const mode = root.querySelector<HTMLSelectElement>('select[data-change="mode"]');
  if (mode) {
    mode.add(new Option("审核后更新", "审核后更新"), 1);
    mode.value = view.state.mode;
    const description = mode.closest("label")?.nextElementSibling;
    if (description && view.state.mode === "审核后更新")
      description.textContent = "对话中的明确偏好和进度可生成修改建议，由你核对后保存。";
  }
  const editor = root.querySelector<HTMLFormElement>('form[data-form="proposal"]');
  const operations = view.proposals.find((proposal) => proposal.id === editor?.dataset.id)?.raw?.operations;
  if (editor && operations && operations.length > 1) {
    editor.querySelector('textarea[name="text"]')?.closest("label")?.remove();
    const fields = document.createDocumentFragment();
    for (const operation of operations) {
      const label = document.createElement("label");
      label.textContent = operation.category || "个人信息";
      if (operation.op === "remove") {
        label.textContent += ` · 移除「${personalValueText(operation.before)}」`;
      } else {
        const input = document.createElement("textarea");
        input.name = operation.operation_id;
        input.required = true;
        input.maxLength = 8000;
        input.value = personalValueText(operation.after);
        label.append(input);
      }
      fields.append(label);
    }
    editor.prepend(fields);
  }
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
    if (!form.querySelector('[data-extension="record-help"]')) {
      const note = document.createElement("p");
      note.dataset.extension = "record-help";
      note.className = "el-note";
      note.textContent = form.dataset.target === "profile"
        ? "推荐会参考「玩法偏好」，例如「喜欢解谜」或「不喜欢回合制」，以及「游玩习惯」，例如「通常每次玩 30 分钟」。"
        : "状态可填：未开始、游玩中、已通关、已搁置／弃坑。章节、进度和目标可按自己的游戏经历记录，Steam 同步会保留这些信息。";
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
