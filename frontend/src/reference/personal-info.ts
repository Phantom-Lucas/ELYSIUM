import { api, patch, post } from "../api/client";
import type { components } from "../api/generated";
import type { ReferenceView, ViewItem } from "./view.js";
import {
  canonicalProfileCategory, formatProfileParts, freeProfileCategory, gameProfileFields, overallProfileFields, profileFormValue,
} from "./profile-fields";

type Schema = components["schemas"];
type Context = Schema["PersonalContextResult"];
type Proposal = Schema["PersonalProposal"];
type Policy = Schema["PersonalPolicy"];
const conversationCategories = [...overallProfileFields, ...gameProfileFields, freeProfileCategory];

export interface FreeProfileNote {
  title: string;
  detail: string;
}

export function readFreeProfileNote(value: unknown): FreeProfileNote | undefined {
  if (value && typeof value === "object" && "title" in value && "detail" in value
      && typeof value.title === "string" && typeof value.detail === "string")
    return { title: value.title, detail: value.detail };
}

// The original sample labels are not persistent identifiers. Use valid, fixed
// UUIDs only while showing the unavailable module's fixtures; live data uses
// the provider's item/proposal IDs unchanged.
function portId(id: string) {
  const sample = /^(p|t|pr)(\d+)$/.exec(id);
  if (!sample) return id;
  const prefix = { p: "10000000", t: "20000000", pr: "30000000" }[sample[1]];
  return `${prefix}-0000-4000-8000-${sample[2].padStart(12, "0")}`;
}

export function personalValueText(value: unknown, category = ""): string {
  if (value == null) return "";
  const parts = formatProfileParts(category, value);
  if (parts) return parts;
  if (typeof value === "string") return value;
  const note = readFreeProfileNote(value);
  if (note) return `${note.title}：${note.detail}`;
  if (typeof value === "object" && "text" in value)
    return String(value.text ?? "");
  return JSON.stringify(value);
}

async function all<T>(path: string): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | null = null;
  do {
    const page: { items: T[]; next_cursor?: string | null } = await api(
      path + (cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""),
    );
    items.push(...page.items);
    cursor = page.next_cursor ?? null;
  } while (cursor);
  return items;
}

/** HTTP adaptation only. The provider owns storage, revisions and policy rules. */
export function personalInfoClient(view: ReferenceView, available: () => boolean) {
  const revisions = new Map<string, number>();
  const policies = new Map<string, Policy>();
  let epoch = 0;
  function target(entryId: string | null | undefined) {
    return view.games.find((game) => game.raw?.id === entryId)?.id || entryId || "profile";
  }
  function itemTarget(key: string) {
    if (key === "profile") return { scope: "global" as const, library_entry_id: null };
    const entry = view.game(key)?.raw;
    if (!entry) throw new Error("请先将游戏添加到游戏库，再维护个人记录。");
    return { scope: "game" as const, library_entry_id: entry.id };
  }
  function item(key: string, id: string): ViewItem | undefined {
    return (key === "profile" ? view.prefs : view.records[key] || []).find((value) => value.id === id);
  }
  function applyContext(result: Context, key: string) {
    if (!["available", "empty"].includes(result.availability))
      throw new Error(result.reason || "画像模块暂不可用，已有展示内容已保留。");
    revisions.set(key, result.revision ?? 0);
    const values: ViewItem[] = (result.items || []).map((value) => ({
      id: value.item_id,
      category: canonicalProfileCategory(value.category),
      storedCategory: value.category,
      rawValue: value.value,
      text: personalValueText(value.value, value.category),
      note: value.category === freeProfileCategory ? readFreeProfileNote(value.value) : undefined,
      locked: value.locked,
      revision: value.revision,
      updatedAt: value.updated_at,
      ...(value.library_entry_id ? { game: target(value.library_entry_id) } : {}),
    }));
    if (key === "profile") view.prefs = values;
    else view.records[key] = values;
  }
  async function loadContext(key: string) {
    if (!available()) return;
    const version = epoch;
    const destination = itemTarget(key);
    const result = await api<Context>(
      key === "profile" ? "/personal-info/profile" : `/personal-info/games/${destination.library_entry_id}`,
    );
    if (version === epoch) applyContext(result, key);
  }
  async function loadProposals() {
    if (!available()) return;
    const version = epoch;
    const values = await all<Proposal>("/personal-info/proposals");
    if (version !== epoch) return;
    view.proposals = values.map((value) => ({
      id: value.proposal_id,
      target: value.target === "global" ? "profile" : target(value.library_entry_id),
      category: value.operations.length === 1 ? canonicalProfileCategory(value.operations[0].category || "个人信息") : "多项变更",
      text: value.operations.map((op) => value.operations.length === 1
        ? personalValueText(op.after, op.category || "") : `${canonicalProfileCategory(op.category || "个人信息")} · ${personalValueText(op.after, op.category || "") || "移除"}`).join("；"),
      before: value.operations.map((op) => value.operations.length === 1
        ? personalValueText(op.before, op.category || "") : `${canonicalProfileCategory(op.category || "个人信息")} · ${personalValueText(op.before, op.category || "") || "空"}`).join("；"),
      evidence: (value.evidence_refs || []).map((source) => source.excerpt).filter(Boolean).join("；"),
      status: value.status === "pending_review" ? "待审核" : value.status,
      raw: value,
    }));
  }
  async function loadPolicies() {
    if (!available()) return;
    const version = epoch;
    const result = await api<Schema["PersonalPolicies"]>("/personal-info/policies");
    if (version !== epoch) return;
    policies.clear();
    for (const value of result.items || []) policies.set(value.category, value);
    const master = policies.get("*")?.mode || "manual";
    view.state.mode = { manual: "自己管理", review: "审核后更新", automatic: "AI 管理", per_category: "部分 AI 管理" }[master];
    const labels = { manual: "仅手动", review: "审核后采用", automatic: "自动采用", per_category: "审核后采用" };
    view.state.rules = Object.fromEntries(
      [...new Set([...conversationCategories, ...[...policies.keys()].map(canonicalProfileCategory)])]
        .filter((category) => category !== "*")
        .map((category) => {
          const legacyModes = new Set((result.items || []).filter((policy) =>
            policy.category !== category && canonicalProfileCategory(policy.category) === category,
          ).map((policy) => policy.mode));
          const oldMode = legacyModes.size === 1 ? [...legacyModes][0] : "manual";
          return [category, labels[policies.get(category)?.mode || oldMode]];
        }),
    );
  }
  async function loadHistory() {
    if (!available()) return;
    const version = epoch;
    const values = await all<Schema["PersonalChange"]>("/personal-info/changes");
    if (version !== epoch) return;
    view.history = values.map((value) => ({
      label: value.label,
      target: value.target === "global" ? "profile" : target(value.library_entry_id),
      undone: value.undone ?? false,
      raw: value,
    }));
  }
  async function refresh(key = "profile") {
    if (!available()) return;
    await Promise.all([loadContext("profile"), loadProposals(), loadPolicies(), loadHistory(),
      ...(key !== "profile" && view.game(key)?.raw ? [loadContext(key)] : [])]);
  }
  async function saveItem(key: string, id: string, category: string, value: unknown) {
    const version = epoch;
    const body = {
      operation_id: crypto.randomUUID(),
      ...itemTarget(key),
      expected_revision: id === "new" ? revisions.get(key) ?? 0 : item(key, id)?.revision ?? 1,
      category,
      value,
    };
    if (id === "new") await post<Schema["PersonalEditResult"]>("/personal-info/items", body);
    else await patch<Schema["PersonalEditResult"]>(`/personal-info/items/${portId(id)}`, body);
    if (version !== epoch) return false;
    await refresh(key);
    return version === epoch;
  }
  return {
    reset() { epoch++; revisions.clear(); policies.clear(); },
    refresh, loadContext, loadProposals, loadPolicies, loadHistory, saveItem,
    async lockItem(key: string, id: string) {
      const current = item(key, id);
      await patch(`/personal-info/items/${portId(id)}/lock`, {
        expected_revision: current?.revision ?? 1, locked: !current?.locked,
      });
      await refresh(key);
    },
    async removeItem(key: string, id: string) {
      await api(`/personal-info/items/${portId(id)}`, {
        method: "DELETE",
        body: JSON.stringify({ operation_id: crypto.randomUUID(), ...itemTarget(key), expected_revision: item(key, id)?.revision ?? 1 }),
      });
      await refresh(key);
    },
    async review(id: string, decision: "accept" | "reject") {
      const proposal = view.proposals.find((value) => value.id === id);
      const result = await post<Schema["ProposalOutcome"]>(`/personal-info/proposals/${portId(id)}/review`, {
        proposal_revision: proposal?.raw?.proposal_revision ?? 1, decision,
      });
      if (!["applied", "rejected", "duplicate"].includes(result.status))
        throw new Error(`提案未完成：${result.status}。请刷新后核对。`);
      await refresh(proposal?.target);
    },
    async editAndAccept(id: string, values: FormData) {
      const proposal = view.proposals.find((entry) => entry.id === id);
      if (!proposal) throw new Error("提案已不在当前列表，请刷新后重试。");
      const operations = proposal.raw?.operations || [{
        operation_id: crypto.randomUUID(), op: "replace", item_id: portId(proposal.item || "p1"),
        category: proposal.category, after: proposal.text,
      } as const];
      const changed = await patch<Schema["ProposalOutcome"]>(`/personal-info/proposals/${portId(id)}`, {
        proposal_revision: proposal.raw?.proposal_revision ?? 1,
        operations: operations.map((operation) => {
          if (operation.op === "remove") return operation;
          const name = operations.length === 1 ? "text" : operation.operation_id;
          const value = profileFormValue(values, operation.category || "", name);
          if (typeof value !== "string" || values.has(`${name}.milestone`)) return { ...operation, after: value };
          const note = operation.category === freeProfileCategory ? readFreeProfileNote(operation.after) : undefined;
          if (note) return { ...operation, after: { ...note, detail: value } };
          if (value === personalValueText(operation.after)) return operation;
          return { ...operation, after: operation.after && typeof operation.after === "object"
            ? { ...operation.after, text: value } : value };
        }),
      });
      if (changed.status !== "pending_review") throw new Error(`提案修改未完成：${changed.status}`);
      const result = await post<Schema["ProposalOutcome"]>(`/personal-info/proposals/${portId(id)}/review`, {
        proposal_revision: changed.proposal_revision, decision: "accept",
      });
      if (!["applied", "duplicate"].includes(result.status)) throw new Error(`提案尚未应用：${result.status}`);
      await refresh(proposal.target);
    },
    async setPolicy(category: string, mode: Policy["mode"]) {
      await patch("/personal-info/policies", { category, mode, expected_revision: policies.get(category)?.revision ?? 0 });
      await loadPolicies();
    },
    async undo(index: number) {
      const change = view.history[index];
      if (!change?.raw) throw new Error("找不到可撤销的修改，请刷新修改记录。");
      await post(`/personal-info/changes/${change.raw.change_id}/undo`, {
        operation_id: crypto.randomUUID(), scope: change.raw.target,
        library_entry_id: change.raw.library_entry_id ?? null, expected_revision: change.raw.revision,
      });
      await refresh(change.target);
    },
  };
}
