// Tiny typed fetch wrapper. Session cookie (`wp_session`) is set by the
// backend on /auth/verify and travels with every same-origin request —
// no Authorization header to manage on the client.

import type {
  ChatHistoryPage,
  IntegrationCard,
  MonitorCall,
  MonitorSummary,
  MonitorTrace,
  MonitorWindow,
  Schedule,
  Task,
  TaskDetail,
  TelegramLinkResponse,
  UsageReport,
  UsageScope,
  UserMe,
  UserProfile,
  VoiceDevice,
  VoicePairCodeResponse,
  WorkspaceFile,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

async function call<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: {
      "content-type": "application/json",
      ...(init.headers || {}),
    },
  });
  if (!resp.ok) {
    let detail: unknown = await resp.text();
    try {
      detail = JSON.parse(detail as string);
      if (
        typeof detail === "object" &&
        detail !== null &&
        "detail" in detail
      ) {
        detail = (detail as { detail: unknown }).detail;
      }
    } catch {
      // keep raw text
    }
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) {
    return undefined as unknown as T;
  }
  return (await resp.json()) as T;
}

// --- auth ---------------------------------------------------------------

export const auth = {
  async requestMagicLink(email: string): Promise<void> {
    await call<{ status: string }>("/auth/magic-link", {
      method: "POST",
      body: JSON.stringify({ email }),
    });
  },
  async verify(token: string): Promise<{ user_id: string; created: boolean }> {
    return call("/auth/verify?token=" + encodeURIComponent(token));
  },
  async me(): Promise<UserMe> {
    return call<UserMe>("/auth/me");
  },
  async logout(): Promise<void> {
    await call<void>("/auth/logout", { method: "POST" });
  },
};

// --- tasks --------------------------------------------------------------

export const tasks = {
  async list(): Promise<Task[]> {
    const r = await call<{ tasks: Task[] }>("/tasks");
    return r.tasks;
  },
  async get(id: string): Promise<TaskDetail> {
    return call<TaskDetail>(`/tasks/${id}`);
  },
  async cancel(id: string): Promise<Task> {
    return call<Task>(`/tasks/${id}/cancel`, { method: "POST" });
  },
};

// --- schedules ----------------------------------------------------------

export const schedules = {
  async list(): Promise<Schedule[]> {
    const r = await call<{ schedules: Schedule[] }>("/schedules");
    return r.schedules;
  },
};

// --- usage --------------------------------------------------------------

export const usage = {
  async get(scope: UsageScope = "default"): Promise<UsageReport> {
    return call<UsageReport>(`/usage?scope=${scope}`);
  },
};

// --- monitoring ---------------------------------------------------------

export const monitor = {
  async summary(window: MonitorWindow = "24h"): Promise<MonitorSummary> {
    return call<MonitorSummary>(`/monitor/summary?window=${window}`);
  },
  async traces(
    window: MonitorWindow = "24h",
    opts: { errors?: boolean; agent?: string } = {},
  ): Promise<MonitorTrace[]> {
    const q = new URLSearchParams({ window });
    if (opts.errors) q.set("errors", "true");
    if (opts.agent) q.set("agent", opts.agent);
    return call<MonitorTrace[]>(`/monitor/traces?${q}`);
  },
  async trace(traceId: string): Promise<MonitorCall[]> {
    return call<MonitorCall[]>(`/monitor/traces/${encodeURIComponent(traceId)}`);
  },
  async errors(window: MonitorWindow = "24h"): Promise<MonitorCall[]> {
    return call<MonitorCall[]>(`/monitor/errors?window=${window}`);
  },
};

// --- workspace ----------------------------------------------------------

export const workspace = {
  async list(): Promise<WorkspaceFile[]> {
    const r = await call<{ files: WorkspaceFile[] }>("/workspace/files");
    return r.files;
  },
  async downloadUrl(id: string): Promise<{ url: string }> {
    return call<{ url: string }>(`/workspace/files/${id}/download-url`);
  },
};

// --- profile ------------------------------------------------------------

export const profile = {
  async get(): Promise<UserProfile> {
    return call<UserProfile>("/me/profile");
  },
  async patch(payload: {
    persona_md?: string;
    preferences?: Record<string, unknown>;
    timezone?: string;
  }): Promise<UserProfile> {
    return call<UserProfile>("/me/profile", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },
};

// --- telegram -----------------------------------------------------------

export const telegram = {
  async mintLink(): Promise<TelegramLinkResponse> {
    return call<TelegramLinkResponse>(
      "/channels/telegram/link-token",
      { method: "POST", body: "{}" },
    );
  },
};

// --- voice devices ------------------------------------------------------

export const voice = {
  async mintPairCode(): Promise<VoicePairCodeResponse> {
    return call<VoicePairCodeResponse>(
      "/channels/voice/pair-code",
      { method: "POST", body: "{}" },
    );
  },
  async devices(): Promise<VoiceDevice[]> {
    return call<VoiceDevice[]>("/channels/voice/devices");
  },
  async revoke(id: string): Promise<void> {
    await call<void>(`/channels/voice/devices/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },
};

// --- integrations (framework: Document Organizer, plugins) --------------

export const integrations = {
  async list(): Promise<IntegrationCard[]> {
    const r = await call<{ integrations: IntegrationCard[] }>("/integrations");
    return r.integrations;
  },
  async connectApiKey(name: string, apiKey: string): Promise<IntegrationCard> {
    return call<IntegrationCard>(
      `/integrations/${encodeURIComponent(name)}/connect`,
      { method: "POST", body: JSON.stringify({ api_key: apiKey }) },
    );
  },
  async disconnect(name: string): Promise<void> {
    await call<unknown>(`/integrations/${encodeURIComponent(name)}`, {
      method: "DELETE",
    });
  },
};

// --- chat history -------------------------------------------------------

export const chat = {
  // Paginated raw message history for the chat surface. Omit `threadId`
  // to load the user's most-recent thread (page refresh). Pass the oldest
  // shown message's `created_at`/`id` as the cursor to page backwards.
  async history(
    opts: {
      threadId?: string | null;
      before?: string;
      beforeId?: string;
      limit?: number;
    } = {},
  ): Promise<ChatHistoryPage> {
    const p = new URLSearchParams();
    if (opts.threadId) p.set("thread_id", opts.threadId);
    if (opts.before) p.set("before", opts.before);
    if (opts.beforeId) p.set("before_id", opts.beforeId);
    if (opts.limit) p.set("limit", String(opts.limit));
    const qs = p.toString();
    return call<ChatHistoryPage>(
      `/channels/web/messages${qs ? "?" + qs : ""}`,
    );
  },
};

// --- ask_user reply -----------------------------------------------------

export const askUser = {
  async submit(question_id: string, answer: string): Promise<void> {
    await call<void>("/channels/web/answer", {
      method: "POST",
      body: JSON.stringify({ question_id, answer }),
    });
  },
};
