import type { Game } from "../api/client";
import type { components } from "../api/generated";
import type { AgentResult, Candidate, PersonalUpdateNotice } from "../api/contracts";
export interface ViewItem {
  id: string;
  category: string;
  storedCategory?: string;
  rawValue?: unknown;
  text: string;
  note?: { title: string; detail: string };
  locked: boolean;
  game?: string;
  revision?: number;
  updatedAt?: string;
}
export interface ViewProposal {
  id: string;
  target: string;
  category: string;
  text: string;
  before: string;
  evidence: string;
  status: string;
  item?: string;
  raw?: components["schemas"]["PersonalProposal"];
}
export interface ViewChange {
  label: string;
  target: string;
  undone: boolean;
  raw?: components["schemas"]["PersonalChange"];
}
export interface ViewGame {
  id: string;
  name: string;
  hours: number | null;
  tags: string;
  owned: boolean;
  last: number;
  manual: boolean;
  note?: string;
  raw?: Game;
  recommendationOnly?: boolean;
}
export interface ViewChat {
  id: string;
  type: "rec" | "guide";
  game?: string;
  title: string;
  serverId?: string;
  messages: Array<{
    role: "user" | "assistant";
    text: string;
    kind?: string;
    ids?: string[];
    requestId?: string;
    personalUpdates?: PersonalUpdateNotice[];
    candidates?: Candidate[];
  }>;
  conditions: {
    scope: string;
    time: string;
    energy: string;
    experience: string[];
  };
  background: string;
  useRecord: boolean;
  depth: string;
  spoiler: string;
  gameVersion?: string;
  customTime?: string;
  pending: boolean;
  draft: string;
  requestId?: string;
  reasons?: Record<string, string>;
  recommendationProgress?: string[];
  guideProgress?: string[];
  guideResults?: Record<string, AgentResult>;
  recommendationResults?: Record<string, AgentResult>;
}
export interface ReferenceState {
  page: string;
  game: string;
  profileTab: string;
  sort: string;
  search: string;
  expanded: boolean;
  cols: number;
  username: string;
  mode: string;
  importTab: string;
  importResult: string;
  authTab: string;
  edit: { id: string; target: string; category?: string } | null;
  toast: string;
  rules: Record<string, string>;
}
export interface ReferenceView {
  state: ReferenceState;
  seed: Array<[number, string, number | null, string]>;
  covers: Record<string, string>;
  games: ViewGame[];
  chats: ViewChat[];
  queue: string[];
  activeRec: string | null;
  activeGuide: string | null;
  records: Record<string, ViewItem[]>;
  prefs: ViewItem[];
  proposals: ViewProposal[];
  history: ViewChange[];
  render(): void;
  libraryHTML(): string;
  current(): ViewChat | undefined;
  game(id: string): ViewGame | undefined;
  newChat(type: "rec" | "guide", game?: string): ViewChat;
}
export function createReferenceView(root: HTMLElement, failedCoverUrls?: ReadonlySet<string>): ReferenceView;
