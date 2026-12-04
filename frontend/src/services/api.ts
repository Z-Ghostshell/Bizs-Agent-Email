import { getApiUrl } from "../config";
import { downloadBlob } from "../utils/downloadBlob";
import type {
  AdminUserOut,
  AliasOut,
  BackfillTargetsOut,
  ComposeResponse,
  ForwardingOut,
  GroupAliasOut,
  GroupOut,
  LoginResponse,
  MailConfigOut,
  MemberOut,
  MessageOut,
  ThreadMessagesOut,
  ThreadSummary,
  DelegationOut,
  EmailRule,
  ImpersonationTargetOut,
  LogOwnerFilter,
  ManualApiKeyOut,
  RuleLogEntry,
  RuleMatchReplayResult,
  RuleScope,
  UnreadCountsOut,
  UserOut,
} from "../types";

const TOKEN_KEY = "hysp_mail_token";
export const IMPERSONATE_USER_ID_KEY = "hysp_mail_impersonate_user_id";
export const IMPERSONATION_REVOKED_EVENT = "hysp-mail-impersonation-revoked";

export function getImpersonateUserId(): string | null {
  return sessionStorage.getItem(IMPERSONATE_USER_ID_KEY);
}

export function setImpersonateUserId(id: string | null) {
  if (id) sessionStorage.setItem(IMPERSONATE_USER_ID_KEY, id);
  else sessionStorage.removeItem(IMPERSONATE_USER_ID_KEY);
}

function shouldSendImpersonateHeader(path: string, _method = "GET"): boolean {
  if (!getImpersonateUserId()) return false;
  if (path.startsWith("/api/v1/settings/aliases")) return false;
  if (path.startsWith("/api/v1/settings/delegations")) return false;
  if (path.startsWith("/api/v1/settings/api-keys")) return false;
  if (path.startsWith("/api/v1/settings/forwarding")) return false;
  if (path.startsWith("/api/v1/auth/me")) return false;
  if (path.startsWith("/api/v1/auth/login")) return false;
  if (path.startsWith("/api/v1/auth/exchange-token")) return false;
  if (path.startsWith("/api/v1/auth/change-password")) return false;
  if (path.startsWith("/api/v1/auth/impersonation-targets")) return false;
  if (path.startsWith("/api/v1/admin")) return false;
  return true;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

/** Turn FastAPI / JSON error bodies into a short user-facing string. */
function messageFromErrorBody(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "Request failed";
  try {
    const data = JSON.parse(trimmed) as { detail?: unknown };
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) {
      const parts = data.detail.map((item) => {
        if (typeof item === "object" && item !== null && "msg" in item) {
          return String((item as { msg: string }).msg);
        }
        return typeof item === "string" ? item : JSON.stringify(item);
      });
      return parts.join(" ");
    }
  } catch {
    // not JSON — return raw (e.g. plain text from a proxy)
  }
  return trimmed;
}

async function apiFetch(path: string, init: RequestInit = {}) {
  const method = (init.method ?? "GET").toUpperCase();
  const token = getToken();
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (shouldSendImpersonateHeader(path, method)) {
    const impersonateId = getImpersonateUserId();
    if (impersonateId) headers["X-Impersonate-User-Id"] = impersonateId;
  }
  if (!headers["Content-Type"] && init.body && typeof init.body === "string") {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`${getApiUrl()}${path}`, { ...init, headers });
  if (res.status === 401) {
    setToken(null);
    setImpersonateUserId(null);
  }
  if (!res.ok) {
    const text = await res.text();
    if (
      res.status === 403 &&
      shouldSendImpersonateHeader(path, method) &&
      (text.includes("Delegation not granted") ||
        text.includes("Exit impersonation"))
    ) {
      setImpersonateUserId(null);
      window.dispatchEvent(new CustomEvent(IMPERSONATION_REVOKED_EVENT));
    }
    throw new Error(messageFromErrorBody(text) || res.statusText);
  }
  if (res.status === 204) return null;
  return res.json();
}

// ── Auth ──────────────────────────────────────────────────────────────────

export async function login(
  email: string,
  password: string,
): Promise<LoginResponse> {
  return apiFetch("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  }) as Promise<LoginResponse>;
}

export async function exchangeLoginToken(
  token: string,
): Promise<LoginResponse> {
  return apiFetch("/api/v1/auth/exchange-token", {
    method: "POST",
    body: JSON.stringify({ token }),
  }) as Promise<LoginResponse>;
}

export async function fetchMe(): Promise<UserOut> {
  return apiFetch("/api/v1/auth/me") as Promise<UserOut>;
}

export async function changePassword(payload: {
  current_password: string;
  new_password: string;
}): Promise<void> {
  await apiFetch("/api/v1/auth/change-password", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchImpersonationTargets(): Promise<
  ImpersonationTargetOut[]
> {
  return apiFetch("/api/v1/auth/impersonation-targets") as Promise<
    ImpersonationTargetOut[]
  >;
}

export async function fetchDelegations(): Promise<DelegationOut[]> {
  return apiFetch("/api/v1/settings/delegations") as Promise<DelegationOut[]>;
}

export async function addDelegation(email: string): Promise<DelegationOut> {
  return apiFetch("/api/v1/settings/delegations", {
    method: "POST",
    body: JSON.stringify({ email }),
  }) as Promise<DelegationOut>;
}

export async function removeDelegation(delegationId: string): Promise<void> {
  await apiFetch(
    `/api/v1/settings/delegations/${encodeURIComponent(delegationId)}`,
    { method: "DELETE" },
  );
}

export async function fetchManualApiKeys(): Promise<ManualApiKeyOut[]> {
  return apiFetch("/api/v1/settings/api-keys") as Promise<ManualApiKeyOut[]>;
}

export async function createManualApiKey(
  name: string,
  canSend = false,
): Promise<ManualApiKeyOut> {
  return apiFetch("/api/v1/settings/api-keys", {
    method: "POST",
    body: JSON.stringify({ name, can_send: canSend }),
  }) as Promise<ManualApiKeyOut>;
}

export async function revokeManualApiKey(keyId: string): Promise<void> {
  await apiFetch(`/api/v1/settings/api-keys/${encodeURIComponent(keyId)}`, {
    method: "DELETE",
  });
}

export async function getConfig(): Promise<MailConfigOut> {
  return apiFetch("/api/v1/config") as Promise<MailConfigOut>;
}

// ── Personal mail ─────────────────────────────────────────────────────────

export async function fetchThreads(
  recipient?: string,
): Promise<ThreadSummary[]> {
  const q =
    recipient && recipient !== "all"
      ? `?recipient=${encodeURIComponent(recipient)}`
      : "";
  return apiFetch(`/api/v1/threads${q}`) as Promise<ThreadSummary[]>;
}

export async function fetchUnreadCounts(): Promise<UnreadCountsOut> {
  return apiFetch("/api/v1/inbox/unread-counts") as Promise<UnreadCountsOut>;
}

export async function setThreadReadState(
  threadId: string,
  unread: boolean,
): Promise<void> {
  await apiFetch(`/api/v1/threads/${encodeURIComponent(threadId)}/read-state`, {
    method: "POST",
    body: JSON.stringify({ unread }),
  });
}

export async function fetchMessages(
  threadId: string,
): Promise<ThreadMessagesOut> {
  return apiFetch(
    `/api/v1/threads/${encodeURIComponent(threadId)}/messages`,
  ) as Promise<ThreadMessagesOut>;
}

export async function reply(
  threadId: string,
  text: string,
  attachments?: {
    filename: string;
    content_type: string;
    content_base64: string;
  }[],
): Promise<MessageOut> {
  return apiFetch(`/api/v1/threads/${encodeURIComponent(threadId)}/reply`, {
    method: "POST",
    body: JSON.stringify({
      text,
      ...(attachments?.length ? { attachments } : {}),
    }),
  }) as Promise<MessageOut>;
}

export async function deleteThread(threadId: string): Promise<void> {
  await apiFetch(`/api/v1/threads/${encodeURIComponent(threadId)}`, {
    method: "DELETE",
  });
}

export function messageAttachmentPath(
  threadId: string,
  messageId: string,
  attachmentIndex: number,
  groupId?: string,
): string {
  if (groupId) {
    return `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/attachments/${attachmentIndex}`;
  }
  return `/api/v1/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/attachments/${attachmentIndex}`;
}

export function messageInlineImagePath(
  threadId: string,
  messageId: string,
  contentId: string,
  groupId?: string,
): string {
  const encodedCid = encodeURIComponent(contentId);
  if (groupId) {
    return `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/inline/${encodedCid}`;
  }
  return `/api/v1/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/inline/${encodedCid}`;
}

function authHeadersForPath(path: string): Record<string, string> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (shouldSendImpersonateHeader(path)) {
    const impersonateId = getImpersonateUserId();
    if (impersonateId) headers["X-Impersonate-User-Id"] = impersonateId;
  }
  return headers;
}

/** Fetch an inbound inline CID image as a Blob (auth + impersonation headers). */
export async function fetchMessageInlineImageBlob(
  threadId: string,
  messageId: string,
  contentId: string,
  groupId?: string,
): Promise<Blob> {
  const path = messageInlineImagePath(threadId, messageId, contentId, groupId);
  const res = await fetch(`${getApiUrl()}${path}`, {
    headers: authHeadersForPath(path),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(messageFromErrorBody(text) || res.statusText);
  }
  return res.blob();
}

/** Fetch an inbound message attachment as a Blob (auth + impersonation headers). */
export async function fetchMessageAttachmentBlob(
  threadId: string,
  messageId: string,
  attachmentIndex: number,
  groupId?: string,
): Promise<Blob> {
  const path = messageAttachmentPath(
    threadId,
    messageId,
    attachmentIndex,
    groupId,
  );
  const res = await fetch(`${getApiUrl()}${path}`, {
    headers: authHeadersForPath(path),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(messageFromErrorBody(text) || res.statusText);
  }
  return res.blob();
}

/** Download an inbound message attachment (auth + impersonation headers). */
export async function downloadMessageAttachment(
  threadId: string,
  messageId: string,
  attachmentIndex: number,
  filename: string,
  groupId?: string,
): Promise<void> {
  const blob = await fetchMessageAttachmentBlob(
    threadId,
    messageId,
    attachmentIndex,
    groupId,
  );
  downloadBlob(blob, filename || "attachment");
}

export async function composeThread(body: {
  to: string;
  cc?: string;
  bcc?: string;
  subject: string;
  text: string;
  from_identity: string;
  attachments?: {
    filename: string;
    content_type: string;
    content_base64: string;
  }[];
}): Promise<ComposeResponse> {
  return apiFetch("/api/v1/threads/compose", {
    method: "POST",
    body: JSON.stringify(body),
  }) as Promise<ComposeResponse>;
}

export async function composeGroupThread(
  groupId: string,
  body: {
    to: string;
    cc?: string;
    bcc?: string;
    subject: string;
    text: string;
    from_identity?: string;
    attachments?: {
      filename: string;
      content_type: string;
      content_base64: string;
    }[];
  },
): Promise<ComposeResponse> {
  return apiFetch(`/api/v1/groups/${encodeURIComponent(groupId)}/compose`, {
    method: "POST",
    body: JSON.stringify(body),
  }) as Promise<ComposeResponse>;
}

// ── Groups ────────────────────────────────────────────────────────────────

export async function fetchGroups(): Promise<GroupOut[]> {
  return apiFetch("/api/v1/groups") as Promise<GroupOut[]>;
}

export async function fetchGroup(groupId: string): Promise<GroupOut> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}`,
  ) as Promise<GroupOut>;
}

export async function updateGroup(
  groupId: string,
  data: { name?: string; description?: string | null },
): Promise<GroupOut> {
  return apiFetch(`/api/v1/groups/${encodeURIComponent(groupId)}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  }) as Promise<GroupOut>;
}

export async function fetchGroupAliases(
  groupId: string,
): Promise<GroupAliasOut[]> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/aliases`,
  ) as Promise<GroupAliasOut[]>;
}

export async function createGroupAlias(
  groupId: string,
  email: string,
  options?: { display_name?: string | null },
): Promise<GroupAliasOut> {
  const body: { email: string; display_name?: string | null } = { email };
  if (options?.display_name !== undefined)
    body.display_name = options.display_name;
  return apiFetch(`/api/v1/groups/${encodeURIComponent(groupId)}/aliases`, {
    method: "POST",
    body: JSON.stringify(body),
  }) as Promise<GroupAliasOut>;
}

export async function updateGroupAlias(
  groupId: string,
  aliasId: string,
  body: { display_name: string | null },
): Promise<GroupAliasOut> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/aliases/${encodeURIComponent(aliasId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  ) as Promise<GroupAliasOut>;
}

export async function deleteGroupAlias(
  groupId: string,
  aliasId: string,
): Promise<void> {
  await apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/aliases/${encodeURIComponent(aliasId)}`,
    { method: "DELETE" },
  );
}

// ── Group threads / messages ──────────────────────────────────────────────

export async function fetchGroupThreads(
  groupId: string,
): Promise<ThreadSummary[]> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/threads`,
  ) as Promise<ThreadSummary[]>;
}

export async function fetchGroupMessages(
  groupId: string,
  threadId: string,
): Promise<ThreadMessagesOut> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}/messages`,
  ) as Promise<ThreadMessagesOut>;
}

export async function replyToGroupThread(
  groupId: string,
  threadId: string,
  text: string,
  attachments?: {
    filename: string;
    content_type: string;
    content_base64: string;
  }[],
): Promise<MessageOut> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}/reply`,
    {
      method: "POST",
      body: JSON.stringify({
        text,
        ...(attachments?.length ? { attachments } : {}),
      }),
    },
  ) as Promise<MessageOut>;
}

export async function deleteGroupThread(
  groupId: string,
  threadId: string,
): Promise<void> {
  await apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}`,
    { method: "DELETE" },
  );
}

export async function setGroupThreadReadState(
  groupId: string,
  threadId: string,
  unread: boolean,
): Promise<void> {
  await apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/threads/${encodeURIComponent(threadId)}/read-state`,
    {
      method: "POST",
      body: JSON.stringify({ unread }),
    },
  );
}

// ── Group members ─────────────────────────────────────────────────────────

export async function fetchGroupMembers(groupId: string): Promise<MemberOut[]> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/members`,
  ) as Promise<MemberOut[]>;
}

export async function addGroupMember(
  groupId: string,
  data: { email: string; role: string },
): Promise<MemberOut> {
  return apiFetch(`/api/v1/groups/${encodeURIComponent(groupId)}/members`, {
    method: "POST",
    body: JSON.stringify(data),
  }) as Promise<MemberOut>;
}

export async function updateGroupMember(
  groupId: string,
  userId: string,
  data: { role: string },
): Promise<MemberOut> {
  return apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(userId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(data),
    },
  ) as Promise<MemberOut>;
}

export async function removeGroupMember(
  groupId: string,
  userId: string,
): Promise<void> {
  await apiFetch(
    `/api/v1/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(userId)}`,
    { method: "DELETE" },
  );
}

// ── Forwarding ────────────────────────────────────────────────────────────

export async function getForwarding(): Promise<ForwardingOut | null> {
  return apiFetch(
    "/api/v1/settings/forwarding",
  ) as Promise<ForwardingOut | null>;
}

export async function setForwarding(email: string): Promise<ForwardingOut> {
  return apiFetch("/api/v1/settings/forwarding", {
    method: "POST",
    body: JSON.stringify({ email }),
  }) as Promise<ForwardingOut>;
}

export async function verifyForwarding(code: string): Promise<ForwardingOut> {
  return apiFetch("/api/v1/settings/forwarding/verify", {
    method: "POST",
    body: JSON.stringify({ code }),
  }) as Promise<ForwardingOut>;
}

export async function resendForwardingCode(): Promise<ForwardingOut> {
  return apiFetch("/api/v1/settings/forwarding/resend-code", {
    method: "POST",
  }) as Promise<ForwardingOut>;
}

export async function deleteForwarding(): Promise<void> {
  await apiFetch("/api/v1/settings/forwarding", { method: "DELETE" });
}

// ── Email aliases ─────────────────────────────────────────────────────────

/** Settings page: always the logged-in user's aliases (no impersonation). */
export async function fetchAliases(): Promise<AliasOut[]> {
  return apiFetch("/api/v1/settings/aliases") as Promise<AliasOut[]>;
}

/** Inbox / compose: grantor's aliases when impersonating. */
export async function fetchMailboxAliases(): Promise<AliasOut[]> {
  const headers: Record<string, string> = {};
  const impersonateId = getImpersonateUserId();
  if (impersonateId) headers["X-Impersonate-User-Id"] = impersonateId;
  return apiFetch("/api/v1/settings/aliases", { headers }) as Promise<
    AliasOut[]
  >;
}

export async function createAlias(
  email: string,
  options?: { display_name?: string | null },
): Promise<AliasOut> {
  const body: { email: string; display_name?: string | null } = { email };
  if (options?.display_name !== undefined)
    body.display_name = options.display_name;
  return apiFetch("/api/v1/settings/aliases", {
    method: "POST",
    body: JSON.stringify(body),
  }) as Promise<AliasOut>;
}

export async function updateAlias(
  aliasId: string,
  body: { display_name: string | null },
): Promise<AliasOut> {
  return apiFetch(`/api/v1/settings/aliases/${encodeURIComponent(aliasId)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  }) as Promise<AliasOut>;
}

export async function deleteAlias(aliasId: string): Promise<void> {
  await apiFetch(`/api/v1/settings/aliases/${encodeURIComponent(aliasId)}`, {
    method: "DELETE",
  });
}

// ── Admin ─────────────────────────────────────────────────────────────────

export type BackfillDirection = "inbound" | "outbound" | "both";

export type BackfillEmlEntry = {
  object_key: string;
  direction: string;
  outcome: string;
  stored_at_ms?: number | null;
  mail_message_id?: string | null;
  error?: string | null;
};

export type BackfillResult = {
  dry_run?: boolean;
  scanned: number;
  ingested: number;
  skipped: number;
  errors: number;
  overwritten?: number;
  inbound_scanned?: number;
  outbound_scanned?: number;
  inbound_ingested?: number;
  outbound_ingested?: number;
  eml_total?: number;
  eml_entries_capped?: boolean;
  sample?: BackfillEmlEntry[];
};

export async function triggerBackfill(options?: {
  userId?: string;
  groupId?: string;
  since?: string;
  until?: string;
  dryRun?: boolean;
  overwrite?: boolean;
  direction?: BackfillDirection;
}): Promise<BackfillResult> {
  const params = new URLSearchParams();
  if (options?.userId) params.set("user_id", options.userId);
  if (options?.groupId) params.set("group_id", options.groupId);
  if (options?.since) params.set("since", options.since);
  if (options?.until) params.set("until", options.until);
  if (options?.dryRun) params.set("dry_run", "true");
  if (options?.overwrite) params.set("overwrite", "true");
  if (options?.direction) params.set("direction", options.direction);
  const q = params.toString();
  return apiFetch(`/api/v1/admin/backfill${q ? `?${q}` : ""}`, {
    method: "POST",
  }) as Promise<BackfillResult>;
}

export async function fetchBackfillTargets(): Promise<BackfillTargetsOut> {
  return apiFetch(
    "/api/v1/admin/backfill/targets",
  ) as Promise<BackfillTargetsOut>;
}

export type PersonalMailOrphansResult = {
  dry_run: boolean;
  would_delete_threads: number;
  would_delete_messages: number;
  deleted_threads: number;
  deleted_messages: number;
  sample_thread_ids: string[];
};

export async function prunePersonalMailOrphans(options?: {
  dryRun?: boolean;
}): Promise<PersonalMailOrphansResult> {
  const dryRun = options?.dryRun ?? true;
  const q = dryRun ? "?dry_run=true" : "?dry_run=false";
  return apiFetch(`/api/v1/admin/personal-mail-orphans${q}`, {
    method: "POST",
  }) as Promise<PersonalMailOrphansResult>;
}

export type BlobPurgeSample = {
  id: string;
  occurred_at: string;
  direction: string;
  mailbox: string | null;
  subject: string | null;
  r2_object_key: string | null;
};

export type BlobPurgeResult = {
  dry_run: boolean;
  matched: number;
  with_blob: number;
  without_blob: number;
  skipped_live_reference?: number;
  by_direction?: Record<string, number>;
  purged_keys: number;
  purged_rows: number;
  errors: number;
  sample: BlobPurgeSample[];
};

export async function purgeDeletedMailBlobs(options?: {
  userId?: string;
  groupId?: string;
  since?: string;
  until?: string;
  dryRun?: boolean;
}): Promise<BlobPurgeResult> {
  const params = new URLSearchParams();
  if (options?.userId) params.set("user_id", options.userId);
  if (options?.groupId) params.set("group_id", options.groupId);
  if (options?.since) params.set("since", options.since);
  if (options?.until) params.set("until", options.until);
  params.set("dry_run", options?.dryRun === false ? "false" : "true");
  const q = params.toString();
  return apiFetch(`/api/v1/admin/deleted-mail/purge?${q}`, {
    method: "POST",
  }) as Promise<BlobPurgeResult>;
}

export type AdminOperationAuditItem = {
  id: string;
  created_at: string;
  actor_user_id: string;
  actor_email: string;
  operation: string;
  request_params: Record<string, unknown>;
  result: Record<string, unknown> | null;
  success: boolean;
  error_detail: string | null;
  duration_ms: number | null;
};

export type AdminOperationAuditsResult = {
  total: number;
  items: AdminOperationAuditItem[];
};

export async function fetchAdminOperationAudits(options?: {
  operation?: string;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminOperationAuditsResult> {
  const params = new URLSearchParams();
  if (options?.operation) params.set("operation", options.operation);
  if (options?.since) params.set("since", options.since);
  if (options?.until) params.set("until", options.until);
  if (options?.limit != null) params.set("limit", String(options.limit));
  if (options?.offset != null) params.set("offset", String(options.offset));
  const q = params.toString();
  return apiFetch(
    `/api/v1/admin/operation-audits${q ? `?${q}` : ""}`,
  ) as Promise<AdminOperationAuditsResult>;
}

export async function downloadAdminOperationAuditResult(
  auditId: string,
): Promise<void> {
  const path = `/api/v1/admin/operation-audits/${encodeURIComponent(auditId)}/result/download`;
  const res = await fetch(`${getApiUrl()}${path}`, {
    headers: authHeadersForPath(path),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(messageFromErrorBody(text) || res.statusText);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `audit-${auditId}-result.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export type SystemOutboundOperationLogItem = {
  id: string;
  created_at: string;
  operation: string;
  trigger: string;
  user_id: string | null;
  user_email: string;
  group_id: string | null;
  group_email: string | null;
  destination_email: string;
  inbound_message_id: string | null;
  subject: string | null;
  send_success: boolean;
  storage_success: boolean;
  resend_id: string | null;
  message_id: string | null;
  r2_bucket: string | null;
  r2_object_key: string | null;
  error_detail: string | null;
};

export type SystemOutboundOperationLogsResult = {
  total: number;
  items: SystemOutboundOperationLogItem[];
};

export async function fetchAdminSystemOperationLogs(options?: {
  operation?: string;
  user_id?: string;
  group_id?: string;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}): Promise<SystemOutboundOperationLogsResult> {
  const params = new URLSearchParams();
  if (options?.operation) params.set("operation", options.operation);
  if (options?.user_id) params.set("user_id", options.user_id);
  if (options?.group_id) params.set("group_id", options.group_id);
  if (options?.since) params.set("since", options.since);
  if (options?.until) params.set("until", options.until);
  if (options?.limit != null) params.set("limit", String(options.limit));
  if (options?.offset != null) params.set("offset", String(options.offset));
  const q = params.toString();
  return apiFetch(
    `/api/v1/admin/system-operation-logs${q ? `?${q}` : ""}`,
  ) as Promise<SystemOutboundOperationLogsResult>;
}

// ── Admin: user management ────────────────────────────────────────────────

export async function fetchAdminUsers(): Promise<AdminUserOut[]> {
  return apiFetch("/api/v1/admin/users") as Promise<AdminUserOut[]>;
}

export async function createAdminUser(data: {
  email: string;
  password: string;
  name?: string;
  role?: string;
}): Promise<AdminUserOut> {
  return apiFetch("/api/v1/admin/users", {
    method: "POST",
    body: JSON.stringify(data),
  }) as Promise<AdminUserOut>;
}

export async function updateAdminUser(
  userId: string,
  data: { role?: string; is_active?: boolean },
): Promise<AdminUserOut> {
  return apiFetch(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  }) as Promise<AdminUserOut>;
}

export async function deleteAdminUser(userId: string): Promise<void> {
  await apiFetch(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
    method: "DELETE",
  });
}

export async function adminDelegateSelf(
  userId: string,
): Promise<DelegationOut> {
  return apiFetch(
    `/api/v1/admin/users/${encodeURIComponent(userId)}/delegate-self`,
    { method: "POST" },
  ) as Promise<DelegationOut>;
}

// ── Admin: group management ───────────────────────────────────────────────

export async function fetchAdminGroups(): Promise<GroupOut[]> {
  return apiFetch("/api/v1/admin/groups") as Promise<GroupOut[]>;
}

export async function createAdminGroup(data: {
  email: string;
  name: string;
  description?: string;
}): Promise<GroupOut> {
  return apiFetch("/api/v1/admin/groups", {
    method: "POST",
    body: JSON.stringify(data),
  }) as Promise<GroupOut>;
}

export async function updateAdminGroup(
  groupId: string,
  data: { name?: string; description?: string | null; is_active?: boolean },
): Promise<GroupOut> {
  return apiFetch(`/api/v1/admin/groups/${encodeURIComponent(groupId)}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  }) as Promise<GroupOut>;
}

export async function deleteAdminGroup(groupId: string): Promise<void> {
  await apiFetch(`/api/v1/admin/groups/${encodeURIComponent(groupId)}`, {
    method: "DELETE",
  });
}

export async function fetchAdminGroupAliases(
  groupId: string,
): Promise<GroupAliasOut[]> {
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/aliases`,
  ) as Promise<GroupAliasOut[]>;
}

export async function createAdminGroupAlias(
  groupId: string,
  email: string,
  options?: { display_name?: string | null },
): Promise<GroupAliasOut> {
  const body: { email: string; display_name?: string | null } = { email };
  if (options?.display_name !== undefined)
    body.display_name = options.display_name;
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/aliases`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  ) as Promise<GroupAliasOut>;
}

export async function updateAdminGroupAlias(
  groupId: string,
  aliasId: string,
  body: { display_name: string | null },
): Promise<GroupAliasOut> {
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/aliases/${encodeURIComponent(aliasId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  ) as Promise<GroupAliasOut>;
}

export async function deleteAdminGroupAlias(
  groupId: string,
  aliasId: string,
): Promise<void> {
  await apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/aliases/${encodeURIComponent(aliasId)}`,
    { method: "DELETE" },
  );
}

export async function fetchAdminGroupMembers(
  groupId: string,
): Promise<MemberOut[]> {
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/members`,
  ) as Promise<MemberOut[]>;
}

export async function addAdminGroupMember(
  groupId: string,
  data: { email: string; role: string },
): Promise<MemberOut> {
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/members`,
    {
      method: "POST",
      body: JSON.stringify(data),
    },
  ) as Promise<MemberOut>;
}

export async function updateAdminGroupMember(
  groupId: string,
  userId: string,
  data: { role: string },
): Promise<MemberOut> {
  return apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(userId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(data),
    },
  ) as Promise<MemberOut>;
}

export async function removeAdminGroupMember(
  groupId: string,
  userId: string,
): Promise<void> {
  await apiFetch(
    `/api/v1/admin/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(userId)}`,
    { method: "DELETE" },
  );
}

// ── Smart email rules ─────────────────────────────────────────────────────

export async function fetchEmailRules(
  scope: RuleScope,
  groupId?: string,
): Promise<EmailRule[]> {
  const params = new URLSearchParams({ scope });
  if (groupId) params.set("group_id", groupId);
  return apiFetch(
    `/api/v1/settings/email-rules?${params.toString()}`,
  ) as Promise<EmailRule[]>;
}

export async function createEmailRule(data: {
  scope: RuleScope;
  group_id?: string;
  name: string;
  prompt: string;
  action: EmailRule["action"];
  forward_to?: string | null;
  reply_prompt?: string | null;
  sendto_prompt?: string | null;
  llm_model?: string | null;
  ocr_model?: string | null;
  vision_model?: string | null;
  image_classify_model?: string | null;
  body_context_chars?: number;
  stop_on_match?: boolean;
  is_enabled?: boolean;
}): Promise<EmailRule> {
  return apiFetch("/api/v1/settings/email-rules", {
    method: "POST",
    body: JSON.stringify(data),
  }) as Promise<EmailRule>;
}

export async function updateEmailRule(
  ruleId: string,
  data: Partial<{
    name: string;
    prompt: string;
    action: EmailRule["action"];
    forward_to: string | null;
    reply_prompt: string | null;
    sendto_prompt: string | null;
    llm_model: string | null;
    ocr_model: string | null;
    vision_model: string | null;
    image_classify_model: string | null;
    body_context_chars: number;
    stop_on_match: boolean;
    is_enabled: boolean;
  }>,
): Promise<EmailRule> {
  return apiFetch(
    `/api/v1/settings/email-rules/${encodeURIComponent(ruleId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(data),
    },
  ) as Promise<EmailRule>;
}

export async function deleteEmailRule(ruleId: string): Promise<void> {
  await apiFetch(`/api/v1/settings/email-rules/${encodeURIComponent(ruleId)}`, {
    method: "DELETE",
  });
}

export async function reorderEmailRules(
  scope: RuleScope,
  ruleIds: string[],
  groupId?: string,
): Promise<EmailRule[]> {
  return apiFetch("/api/v1/settings/email-rules/reorder", {
    method: "PUT",
    body: JSON.stringify({
      scope,
      group_id: groupId ?? null,
      rule_ids: ruleIds,
    }),
  }) as Promise<EmailRule[]>;
}

export async function fetchRuleLogs(options?: {
  ownerFilter?: LogOwnerFilter;
  groupId?: string;
  limit?: number;
  offset?: number;
}): Promise<RuleLogEntry[]> {
  const params = new URLSearchParams();
  params.set("owner_filter", options?.ownerFilter ?? "all");
  if (options?.groupId) params.set("group_id", options.groupId);
  if (options?.limit != null) params.set("limit", String(options.limit));
  if (options?.offset != null) params.set("offset", String(options.offset));
  return apiFetch(
    `/api/v1/settings/email-rules/logs?${params.toString()}`,
  ) as Promise<RuleLogEntry[]>;
}

export async function replayRuleMatch(
  logId: string,
): Promise<RuleMatchReplayResult> {
  return apiFetch(`/api/v1/settings/email-rules/logs/${logId}/replay`, {
    method: "POST",
    body: JSON.stringify({}),
  }) as Promise<RuleMatchReplayResult>;
}
