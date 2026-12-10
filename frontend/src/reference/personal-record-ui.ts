import type { ReferenceView, ViewChat } from "./view.js";
import { personalValueText, readFreeProfileNote } from "./personal-info";
import {
  canonicalProfileCategory, freeProfileCategory, gameProfileFields, overallProfileFields, profileFieldInputs,
} from "./profile-fields";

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
        line.textContent = update.categories.includes(freeProfileCategory)
          ? "自由条目可能已满，或已有条目无法修改。请在画像中核对。"
          : `「${categories}」存在锁定或记录冲突，请在画像中核对。`;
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
  for (const proposal of view.proposals) {
    const steps = proposal.raw?.operations;
    if (steps?.length !== 1 || steps[0].op !== "remove") continue;
    for (const button of root.querySelectorAll<HTMLButtonElement>('[data-action="edit-proposal"]'))
      if (button.dataset.id === proposal.id) button.remove();
  }
  const editor = root.querySelector<HTMLFormElement>('form[data-form="proposal"]');
  const operations = view.proposals.find((proposal) => proposal.id === editor?.dataset.id)?.raw?.operations;
  if (editor && operations?.length === 1) {
    const category = operations[0].category || "";
    const note = category === freeProfileCategory ? readFreeProfileNote(operations[0].after) : undefined;
    const input = editor.querySelector<HTMLTextAreaElement>('textarea[name="text"]');
    const structured = profileFieldInputs(category, category, operations[0].after);
    if (structured) {
      input?.closest("label")?.replaceWith(structured);
    } else if (note && input) {
      input.value = note.detail;
      input.maxLength = 240;
    }
  }
  if (editor && operations && operations.length > 1) {
    editor.querySelector('textarea[name="text"]')?.closest("label")?.remove();
    const fields = document.createDocumentFragment();
    for (const operation of operations) {
      const category = operation.category || "个人信息";
      const label = document.createElement("label");
      label.textContent = canonicalProfileCategory(category);
      if (operation.op === "remove") {
        label.textContent += ` · 移除「${personalValueText(operation.before, category)}」`;
      } else {
        const structured = profileFieldInputs(category, category, operation.after, operation.operation_id);
        if (structured) {
          const heading = document.createElement("p");
          heading.textContent = label.textContent;
          structured.prepend(heading);
          fields.append(structured);
          continue;
        }
        const input = document.createElement("textarea");
        input.name = operation.operation_id;
        input.required = true;
        const note = operation.category === freeProfileCategory ? readFreeProfileNote(operation.after) : undefined;
        input.maxLength = note ? 240 : 8000;
        input.value = note?.detail ?? personalValueText(operation.after);
        if (note) label.textContent += ` · ${note.title}`;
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
      for (const [label, category] of [["记录状态", "游玩状态"], ["记录进度", "当前进度"], ["记录目标", "当前目标"], ["记录环境", "游玩环境"]]) {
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
    const original = form.querySelector<HTMLInputElement>('input[name="category"]');
    if (!original) continue;
    const text = form.elements.namedItem("text") as HTMLTextAreaElement;
    const global = form.dataset.target === "profile";
    const items = global ? view.prefs : view.records[form.dataset.target!] || [];
    const current = items.find((item) => item.id === form.dataset.id);
    const selected = view.state.edit?.category || original.value;
    const category = document.createElement("select");
    category.name = original.name;
    const fields = [...(global ? overallProfileFields : gameProfileFields), freeProfileCategory];
    if (current && !fields.includes(current.category)) fields.push(current.category);
    for (const field of fields)
      category.add(new Option(field, field));
    category.value = fields.includes(selected) ? selected : fields[0];
    original.replaceWith(category);

    const titleLabel = document.createElement("label");
    const title = document.createElement("input");
    titleLabel.textContent = "条目标题";
    title.name = "noteTitle";
    title.maxLength = 32;
    title.value = current?.note?.title || "";
    titleLabel.append(title);
    const textLabel = text.closest("label");
    const extra = document.createElement("div");
    textLabel?.before(titleLabel, extra);
    if (current?.note) text.value = current.note.detail;

    const help = document.createElement("p");
    help.className = "el-note";
    help.setAttribute("aria-live", "polite");
    form.prepend(help);
    function updateFields() {
      const isFree = category.value === freeProfileCategory;
      const storedValue = current?.category === category.value ? current.rawValue : undefined;
      const structured = profileFieldInputs(category.value, current?.storedCategory || category.value, storedValue);
      extra.replaceChildren(...(structured ? [structured] : []));
      extra.hidden = !structured;
      if (textLabel) textLabel.hidden = Boolean(structured);
      text.disabled = Boolean(structured);
      text.required = !structured;
      titleLabel.hidden = title.disabled = !isFree;
      title.required = isFree;
      text.maxLength = isFree ? 240 : 8000;
      const used = items.filter((item) => item.category === freeProfileCategory).length;
      help.textContent = isFree
        ? `已使用 ${used}/${global ? 5 : 3} 条。用一两句话记录预设字段未涵盖的长期偏好或约束。`
        : global
          ? "单次游玩时长可填范围，如「通常每次玩30–60分钟」。攻略帮助偏好会用于新聊天。"
          : "当前进度可记录章节和已完成的关键节点。游玩环境可补充版本、难度、模式和模组。";
    }
    category.addEventListener("change", updateFields);
    updateFields();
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
