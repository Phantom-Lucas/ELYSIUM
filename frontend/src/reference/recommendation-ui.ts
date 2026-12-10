import type { Candidate } from "../api/contracts";
import type { ViewChat } from "./view.js";

export interface LibraryAnalysis {
  status: "empty" | "queued" | "running" | "ready" | "failed";
  stale: boolean;
  updated_at: string | null;
  result: {
    total: number;
    played: number;
    with_baseline: number;
    preferences: Array<{ tag: string; sample_count: number; examples: string[] }>;
    comparisons?: Array<{
      title: string;
      minutes: number;
      median_minutes: number | null;
      average_minutes: number | null;
      source_url: string | null;
    }>;
  } | null;
}

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K, text: string, className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text: string, action: string, primary = false) {
  const node = element("button", text, `${primary ? "el-primary" : "el-quiet"} cursor-interaction`);
  node.type = "button";
  node.dataset.action = action;
  return node;
}

export function consentControl(consent: boolean, use = "推荐") {
  const row = element("div", "", "el-row");
  row.append(
    element("span", consent ? "已授权使用必要的 AI 上下文" : `开始前，请同意将必要的${use}上下文发送给 AI 服务。`, "el-small el-muted"),
    button(consent ? "撤回 AI 授权" : "同意 AI 授权", "recommendation-consent", !consent),
  );
  return row;
}

function sourceLink(value: string | null, label: string) {
  if (!value || !URL.canParse(value)) return null;
  const url = new URL(value);
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const link = element("a", label);
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

export function renderLibraryAnalysis(
  root: HTMLElement, open: boolean, analysis: LibraryAnalysis | null,
  loading: boolean, consent: boolean,
) {
  const tools = root.querySelector(".el-tools");
  if (!tools) return;
  let toggle = tools.querySelector<HTMLButtonElement>('[data-action="library-analysis"]');
  if (!toggle) {
    toggle = button("游戏库分析", "library-analysis");
    tools.append(toggle);
  }
  toggle.setAttribute("aria-expanded", String(open));
  toggle.setAttribute("aria-controls", "elysium-library-analysis");
  if (!open) return;
  const panel = element("section", "", "el-section el-stack");
  panel.id = "elysium-library-analysis";
  panel.dataset.extension = "library-analysis";
  const heading = element("div", "", "el-row el-between");
  const refresh = button(analysis?.result ? "刷新分析" : "开始分析", "refresh-library-analysis", true);
  const running = analysis?.status === "running" || analysis?.status === "queued";
  refresh.disabled = !consent || loading || running;
  heading.append(element("h3", "游戏库分析"), refresh);
  panel.append(heading, consentControl(consent));
  const status = element("p", loading ? "正在读取分析…" : running
    ? "正在后台分析游戏库，可继续浏览或发起推荐。"
    : analysis?.status === "failed"
      ? "本次分析未完成，可以重新刷新。"
      : analysis?.result ? "" : "还没有游戏库分析。", "el-note");
  if (status.textContent) {
    status.setAttribute("role", "status");
    panel.append(status);
  }
  if (analysis?.result) {
    const { total, played, with_baseline, preferences } = analysis.result;
    const date = analysis.updated_at ? new Date(analysis.updated_at).toLocaleString() : "";
    panel.append(element("p", `已分析 ${total} 款 · 有游玩记录 ${played} 款 · 可对比群体时长 ${with_baseline} 款`));
    if (date) panel.append(element("p", `更新于 ${date}${analysis.stale ? " · 资料有更新，等待重新分析" : ""}`, "el-small el-muted"));
    if (preferences.length) {
      const list = element("ul", "");
      for (const item of preferences.slice(0, 8))
        list.append(element("li", `${item.tag} · ${item.sample_count} 款样本 · ${item.examples.join("、")}`));
      panel.append(list);
    } else panel.append(element("p", "可用的游玩偏好信号不足，推荐仍会结合本轮要求和整体画像。", "el-note"));
    if (analysis.result.comparisons?.length) {
      const format = (minutes: number | null) => minutes == null
        ? "待补充" : minutes < 60 ? `${minutes} 分钟` : `${Math.round(minutes / 6) / 10} 小时`;
      const details = element("details", "");
      details.append(element("summary", "查看时长对比样例"));
      for (const item of analysis.result.comparisons) {
        const row = element("p", `${item.title} · 你的时长 ${format(item.minutes)} · 群体中位数 ${format(item.median_minutes)} · 平均 ${format(item.average_minutes)} `, "el-small");
        const link = sourceLink(item.source_url, "统计来源");
        if (link) row.append(link);
        details.append(row);
      }
      panel.append(details);
    }
  }
  tools.after(panel);
}

export function renderRecommendationProgress(root: HTMLElement, chat: ViewChat) {
  root.querySelector('[data-extension="recommendation-progress"]')?.remove();
  if (!chat.recommendationProgress?.length) return;
  const list = element("ol", "");
  for (const message of chat.recommendationProgress) list.append(element("li", message));
  const box = element("details", "", "el-section");
  box.dataset.extension = "recommendation-progress";
  box.open = chat.pending;
  if (chat.pending) list.setAttribute("aria-live", "polite");
  box.append(element("summary", chat.pending ? "推荐进行中" : "本轮推荐过程"), list);
  root.querySelector(".el-chat-title")?.after(box);
}

export function renderRecommendationChat(root: HTMLElement, chat: ViewChat, consent: boolean) {
  const header = root.querySelector(".el-chat-title");
  if (!header) return;
  header.querySelector(".el-row > .el-muted")?.remove();
  header.append(consentControl(consent));
  renderRecommendationProgress(root, chat);
  const batches = chat.messages.flatMap((message) => message.candidates?.length ? [message.candidates] : []);
  let batchIndex = 0;
  for (const answer of root.querySelectorAll<HTMLElement>(".el-answer")) {
    const cards = [...answer.querySelectorAll<HTMLElement>(".el-result")];
    if (!cards.length) continue;
    const batch = batches[batchIndex++];
    if (!batch) continue;
    if (batch.every((candidate) => candidate.ownership !== "owned")) {
      answer.querySelector(":scope > p.el-note")?.remove();
    }
    for (const [index, card] of cards.entries()) {
      if (batch[index]) renderCandidate(card, batch[index]);
    }
  }
}

function renderCandidate(card: HTMLElement, candidate: Candidate) {
  const reason = card.querySelector("p");
  if (reason) {
    reason.textContent = candidate.card_copy?.match || candidate.reason;
    const gameplay = candidate.card_copy?.gameplay;
    if (gameplay && gameplay !== reason.textContent) reason.before(element("p", gameplay));
  }
  const detail = card.querySelector<HTMLButtonElement>('[data-action="detail"]');
  const outside = detail?.dataset.id === candidate.game_ref;
  const label = card.querySelector(".el-tag");
  if (label) {
    label.textContent = { owned: "已拥有", not_owned: outside ? "未在库中" : "未拥有", unknown: "拥有状态未知" }[candidate.ownership];
    if (candidate.fit === "partial") label.after(element("span", "备选 · 部分匹配", "el-tag el-warning"));
  }
  if (outside && candidate.steam_app_id) {
    const url = `https://store.steampowered.com/app/${candidate.steam_app_id}/`;
    const link = sourceLink(url, "查看 Steam 商店 ↗");
    if (link) card.querySelector(".el-row")?.replaceChildren(link);
  }
  const tradeoffs = card.querySelector("p.el-muted");
  const firstLimit = candidate.limitations[0]?.split(/[。！？；\n]/, 1)[0].trim() || "";
  const preview = firstLimit.length > 60 ? `${firstLimit.slice(0, 59)}…` : firstLimit;
  const caution = (candidate.card_copy?.caution || preview).trim().replace(/[。！？.!?]+$/, "");
  if (caution && tradeoffs) {
    tradeoffs.textContent = /…$/.test(caution) ? caution : `${caution}。`;
    tradeoffs.classList.add("el-recommendation-caution");
  } else tradeoffs?.remove();

  const more = candidate.limitations.filter((limit) => limit.trim().replace(/[。！？.!?]+$/, "") !== caution);
  const placeholder = card.querySelector("details");
  if (!placeholder) return;
  if (!candidate.evidence.length && !more.length) {
    placeholder.remove();
    return;
  }
  const details = element("details", "");
  details.append(element("summary", candidate.evidence.length ? "查看推荐依据" : "查看取舍"));
  for (const evidence of candidate.evidence) {
    if (evidence.excerpt) details.append(element("p", evidence.excerpt, "el-small"));
    const hostname = evidence.url && URL.canParse(evidence.url) ? new URL(evidence.url).hostname : "";
    const link = sourceLink(evidence.url, `${evidence.applicability || "来源"} · ${hostname}`);
    if (link) details.append(link);
  }
  if (more.length) {
    const list = element("ul", "", "el-small el-muted");
    for (const limit of more) list.append(element("li", limit));
    details.append(list);
  }
  placeholder.replaceWith(details);
}
