import type { components } from "./generated";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}
let csrf: string | null = null;
async function csrfToken(signal?: AbortSignal | null) {
  const response = await fetch("/api/v1/auth/csrf", {
    credentials: "same-origin",
    signal,
  });
  if (!response.ok) throw new Error("无法初始化请求，请检查后端是否运行");
  csrf = (await response.json()).csrf_token;
  return csrf!;
}
export async function api<T>(
  path: string,
  options: RequestInit = {},
  retry = true,
): Promise<T> {
  const method = options.method || "GET";
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  if (!["GET", "HEAD"].includes(method))
    headers.set("X-CSRF-Token", csrf || (await csrfToken(options.signal)));
  let response: Response;
  try {
    response = await fetch("/api/v1" + path, {
      ...options,
      headers,
      credentials: "same-origin",
    });
  } catch {
    throw new Error("无法连接服务，请检查网络或后端运行状态");
  }
  let data;
  try {
    data = response.status === 204 ? null : await response.json();
  } catch {
    throw new ApiError(
      response.status,
      "INVALID_SERVER_RESPONSE",
      "服务响应异常，请稍后重试",
    );
  }
  if (response.status === 403 && data?.error?.code === "CSRF_FAILED" && retry) {
    csrf = null;
    return api<T>(path, options, false);
  }
  if (!response.ok)
    throw new ApiError(
      response.status,
      data?.error?.code || "REQUEST_FAILED",
      data?.error?.message || "请求失败",
    );
  if (path.startsWith("/auth/")) csrf = null;
  return data as T;
}
export const post = <T>(path: string, body?: unknown, headers?: HeadersInit) =>
  api<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    headers,
  });
export const patch = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(body) });

export interface User {
  id: string;
  username: string;
  mode?: "real" | "demo";
  settings: {
    ai_context_consent: boolean;
    default_retention: "session" | "saved_30d";
  };
}
export interface Capabilities {
  mode: "unified" | "real" | "demo";
  demo_available?: boolean;
  library_analysis?: boolean;
  game_metadata?: boolean;
  steam_configured: boolean;
  modules: Record<
    "recommendation" | "guide" | "personal_info",
    { available: boolean }
  >;
}
export type GameMetadataStatus = components["schemas"]["MetadataStatus"];

export interface SourcedGameMetadata<T> {
  value: T;
  source: "steam_store" | "steamspy" | "inference";
  url: string;
}

export interface Game {
  id: string;
  game_ref: string;
  display_name: string;
  platform: string;
  external_id: string | null;
  identity_status: string;
  ownership: "owned" | "not_owned" | "unknown";
  hidden: boolean;
  archived: boolean;
  revision: number;
  created_at?: string;
  facts?: Array<{
    id: string;
    type: string;
    value: unknown;
    source_kind: string;
    source_url: string | null;
    fetched_at: string;
    availability: string;
  }>;
  platform_data: null | {
    name: string;
    app_id: number;
    playtime_minutes: number;
    image_ref: string | null;
    fetched_at: string;
  };
  personal_info: { availability: string };
  store_metadata?: {
    genres?: string[];
    tags?: SourcedGameMetadata<string[]>;
    description?: SourcedGameMetadata<string>;
    url: string;
    fetched_at: string | null;
  } | null;
}
export interface LibraryPage {
  items: Game[];
  total: number;
  next_cursor: string | null;
  stats: { games: number; playtime_minutes: number };
}
export interface Chat {
  id: string;
  kind: "recommendation" | "guide";
  game_ref: string | null;
  title: string;
  retention: "session" | "saved_30d";
  revision: number;
  context_available: boolean;
}
export type Message = components["schemas"]["ConversationMessage"];
export interface ImportJob {
  id: string;
  status: string;
  counts: Record<string, number>;
  error_code: string | null;
}
export interface SteamState {
  linked: boolean;
  steam_id: string | null;
  last_success_at: string | null;
  latest_import: ImportJob | null;
  api_key_configured?: boolean;
  api_key_source?: "user" | "server" | null;
  api_key_updated_at?: string | null;
}
export interface SteamPreview {
  id: string;
  steam_id: string;
  expires_at: string;
  items: { app_id: number; name: string; playtime_minutes: number; already_imported: boolean }[];
}
export interface Task {
  request_id: string;
  session_id: string;
  status: string;
  events_url: string;
  error_code: string | null;
}
