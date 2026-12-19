/** Reserved module contracts. This file contains no profile business logic or Agent implementation. */
import type { components } from "./generated";

export type PersonalUpdateNotice = components["schemas"]["PersonalUpdateNotice"];

export type Availability =
  "available" | "empty" | "unavailable" | "not_implemented";
export interface EvidenceRef {
  source_id: string;
  kind: "platform" | "user" | "web" | "inference";
  url: string | null;
  excerpt: string;
  retrieved_at: string;
  applicability: string;
}
export interface PersonalItem {
  item_id: string;
  scope: "global" | "game";
  category: string;
  value: unknown;
  revision: number;
  locked: boolean;
  library_entry_id: string | null;
  sources: EvidenceRef[];
  updated_at: string;
}
export interface PersonalContextResult {
  availability: Availability;
  items: PersonalItem[];
  revision: number | null;
  reason: string | null;
}
export interface ChangeOperation {
  operation_id: string;
  op: "add" | "replace" | "remove";
  item_id: string | null;
  temporary_id: string | null;
  before: unknown;
  after: unknown;
}
export interface ChangeProposal {
  proposal_id: string;
  target: "global" | "game";
  library_entry_id: string | null;
  base_revision: number;
  proposal_revision: number;
  operations: ChangeOperation[];
  evidence_refs: EvidenceRef[];
}
export interface ProposalOutcome {
  proposal_id: string;
  status:
    | "pending_review"
    | "applied"
    | "rejected"
    | "conflict"
    | "manual_required"
    | "duplicate"
    | "not_implemented";
  proposal_revision: number;
  change_id: string | null;
  conflicts: Record<string, unknown>[];
}
export interface Candidate {
  game_ref: string;
  rank: number;
  title: string;
  steam_app_id?: number | null;
  fit?: "direct" | "partial" | null;
  ownership: "owned" | "not_owned" | "unknown";
  reason: string;
  limitations: string[];
  evidence: EvidenceRef[];
  card_copy?: components["schemas"]["RecommendationCardCopy"] | null;
}
export interface GuideAnswer {
  answer_type?: "steps" | "overview";
  steps: components["schemas"]["GuideStep"][];
  depth: "hint" | "detailed" | "solution";
  spoiler_scope: "current_progress" | "current_game" | "unrestricted";
  game_version: string | null;
  mode: string | null;
  partial: boolean;
  partial_reason?: string | null;
}
export interface AgentResult {
  kind: "clarification" | "answer" | "recommendation_batch";
  content: string;
  batch_id: string | null;
  candidates: Candidate[];
  evidence: EvidenceRef[];
  guide?: GuideAnswer | null;
  personal_updates?: PersonalUpdateNotice[];
  state_patch: Record<string, unknown>;
}
export interface AgentEvent {
  request_id: string;
  event_id: number;
  type: "status" | "result" | "personal_update_status" | "error";
  data: Record<string, unknown>;
}
