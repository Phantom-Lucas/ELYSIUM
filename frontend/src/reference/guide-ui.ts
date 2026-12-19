import { consentControl } from "./recommendation-ui";
import { guideDepthLabels } from "./profile-fields";
import type { ViewChat } from "./view.js";

function element<K extends keyof HTMLElementTagNameMap>(tag: K, content: string, className?: string) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (className) node.className = className;
  return node;
}

function action(text: string, name: string) {
  const control = element("button", text, "el-quiet cursor-interaction");
  control.type = "button";
  control.dataset.action = name;
  return control;
}

const scopeLabels = {
  current_progress: "当前进度以内",
  current_game: "仅讨论本题",
  unrestricted: "本题允许涉及后续",
};

const supplementLabels = { game_knowledge: "游戏常识", practical_tip: "玩法建议" };

export function renderGuideProgress(root: HTMLElement, chat: ViewChat) {
  root.querySelector('[data-extension="guide-progress"]')?.remove();
  if (!chat.guideProgress?.length) return;
  const box = element("details", "", "el-section");
  box.dataset.extension = "guide-progress";
  box.open = chat.pending;
  const list = element("ol", "");
  if (chat.pending) list.setAttribute("aria-live", "polite");
  for (const note of chat.guideProgress) list.append(element("li", note));
  box.append(element("summary", chat.pending ? "正在核对攻略" : "本轮攻略查证过程"), list);
  root.querySelector(".el-chat-title")?.after(box);
}

export function renderGuideChat(root: HTMLElement, chat: ViewChat, consent: boolean) {
  const header = root.querySelector(".el-chat-title");
  if (!header) return;
  header.querySelector(".el-row > .el-muted")?.remove();
  header.append(consentControl(consent, "攻略"));
  const fields = root.querySelector('.el-chat-layout [data-change="depth"]')?.closest(".el-form-grid");
  if (fields) {
    const label = element("label", "游戏版本 · 可选");
    const version = element("input", "");
    version.dataset.input = "game-version";
    version.value = chat.gameVersion || "";
    version.maxLength = 120;
    version.placeholder = "例如 1.4.4";
    label.append(version);
    fields.append(label);
  }
  const pending = root.querySelector<HTMLElement>('.el-chat-layout > section > [role="status"]');
  if (pending) pending.textContent = "正在核对游戏资料和提示范围…";
  renderGuideProgress(root, chat);

  const messages = root.querySelector(".el-messages");
  for (const [index, message] of chat.messages.entries()) {
    const result = message.role === "assistant" && message.requestId ? chat.guideResults?.[message.requestId] : null;
    const block = messages?.children[index];
    if (!result?.guide || !block) continue;
    const guide = result.guide;
    const overview = guide.answer_type === "overview";
    const labels = [overview ? "玩法概览" : guideDepthLabels[guide.depth], scopeLabels[guide.spoiler_scope]];
    if (guide.game_version) labels.push(`版本 ${guide.game_version}`);
    if (guide.mode) labels.push(guide.mode);
    const sources = new Map(result.evidence.map((source) => [source.source_id, source]));
    const numbered = new Map(result.evidence.map((source, index) => [source.source_id, index + 1]));
    const steps = element(overview ? "ul" : "ol", "", "el-guide-points");
    for (const step of guide.steps) {
      const row = element("li", "");
      const paragraph = element("p", step.text);
      const citations = element("span", "", "el-guide-references");
      for (const id of step.source_ids) {
        const source = sources.get(id);
        if (!source?.url || !URL.canParse(source.url)) continue;
        const url = new URL(source.url);
        if (url.protocol !== "https:" && url.protocol !== "http:") continue;
        const link = element("a", `来源 ${numbered.get(id)} · ${url.hostname}`);
        link.href = url.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        citations.append(" ", link);
      }
      if (step.basis && step.basis !== "source") {
        citations.append(" ", element("span", supplementLabels[step.basis]));
      }
      if (citations.hasChildNodes()) paragraph.append(citations);
      row.append(paragraph);
      steps.append(row);
    }
    block.replaceChildren(
      element("div", "ELYSIUM", "el-assistant-name"),
      element("p", labels.join(" · "), "el-muted el-small"),
      steps,
    );
    if (guide.partial) block.append(element("p", guide.partial_reason || "还有部分细节有待确认。", "el-note"));
    if (!overview && index === chat.messages.length - 1 && !chat.pending) {
      const controls = element("div", "", "el-actions");
      if (guide.depth !== "solution") controls.append(action("再具体一点", "deeper"));
      controls.append(action("我试过了，仍然无效", "failed-attempt"));
      block.append(controls);
    }
  }
}
