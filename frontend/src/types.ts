export type UserOut = {
  id: string;
  email: string;
  name: string;
  role: string; // "admin" | "user"
};

export type LoginResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserOut;
};

export type ThreadSummary = {
  id: string;
  subject: string;
  last_activity_at: string;
  message_count: number;
  /** Latest inbound recipient (normalized); used for mailbox badges on "All" */
  mailbox_address?: string | null;
  /** Plain-text preview from the latest message */
  preview?: string | null;
  /** True when any message in the thread has downloadable attachments */
  has_attachments?: boolean;
  /** True when the thread has at least one inbound unread message */
  unread?: boolean;
};

export type AttachmentMetaOut = {
  filename: string;
  content_type: string;
  size: number;
};

export type OutboundSource = "smart_rule" | "agent";

export type MessageOut = {
  id: string;
  thread_id: string;
  direction: string;
  from_address: string;
  to_address: string;
  subject: string | null;
  text_body: string;
  html_body: string | null;
  message_id: string | null;
  occurred_at: string;
  forwarded_to: string | null;
  has_attachments?: boolean;
  attachment_meta?: AttachmentMetaOut[] | null;
  outbound_source?: OutboundSource | null;
  outbound_source_label?: string | null;
};

export type GroupOut = {
  id: string;
  email: string;
  name: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
  /** Current user's role in this group (from GET /api/v1/groups). */
  my_role?: string;
};

export type MemberOut = {
  user_id: string;
  email: string;
  name: string;
  role: string; // "owner" | "manager" | "member" | "viewer"
  created_at: string;
};

export type ForwardingOut = {
  forward_email: string;
  is_verified: boolean;
  code_expires_at: string | null;
};

export type AliasOut = {
  id: string;
  email: string;
  display_name: string | null;
  created_at: string;
};

/** Group email alias (same shape as personal `AliasOut`). */
export type GroupAliasOut = {
  id: string;
  email: string;
  display_name: string | null;
  created_at: string;
};

export type ThreadMessagesOut = {
  messages: MessageOut[];
  reply_from_address: string | null;
  reply_from_display_name: string | null;
};

export type ComposeResponse = {
  thread_id: string;
  message: MessageOut;
};

export type AdminUserOut = {
  id: string;
  email: string;
  name: string;
  role: string; // "admin" | "user"
  is_active: boolean;
  created_at: string;
  /** True when the signed-in admin is already a delegate of this user. */
  i_am_delegate: boolean;
};

export type MailConfigOut = {
  primary_domain: string;
  supported_domains: string[];
};

export type BackfillTargetUserOut = {
  id: string;
  email: string;
  name: string | null;
  is_active: boolean;
  domain: string;
  mailbox_addresses: string[];
};

export type BackfillTargetGroupOut = {
  id: string;
  email: string;
  name: string;
  is_active: boolean;
  domain: string;
  mailbox_addresses: string[];
};

export type BackfillTargetsOut = {
  primary_domain: string;
  supported_domains: string[];
  users: BackfillTargetUserOut[];
  groups: BackfillTargetGroupOut[];
};

export type DelegationOut = {
  id: string;
  delegate_email: string;
  delegate_name: string;
  created_at: string;
};

export type ManualApiKeyOut = {
  id: string;
  name: string;
  key_prefix: string;
  api_key: string | null;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
};

export type ImpersonationTargetOut = {
  id: string;
  email: string;
  name: string;
  unread_count?: number;
};

export type MailboxUnreadCount = {
  address: string;
  count: number;
};

export type GroupUnreadCount = {
  group_id: string;
  unread_count: number;
};

export type UnreadCountsOut = {
  inbox_total: number;
  by_mailbox: MailboxUnreadCount[];
  groups: GroupUnreadCount[];
};

export type RuleAction = "nop" | "reply" | "forward" | "sendto";
export type RuleScope = "personal" | "group";
export type LogOwnerFilter = "all" | "personal" | "group";

export type EmailRule = {
  id: string;
  name: string;
  prompt: string;
  action: RuleAction;
  forward_to: string | null;
  reply_prompt: string | null;
  sendto_prompt: string | null;
  llm_model: string | null;
  ocr_model: string | null;
  vision_model: string | null;
  image_classify_model: string | null;
  body_context_chars: number;
  position: number;
  stop_on_match: boolean;
  is_enabled: boolean;
  user_id: string | null;
  group_id: string | null;
  created_at: string;
  updated_at: string;
};

export type TraceKvRow = {
  label: string;
  value: string;
};

export type TraceDisplayBlock = {
  kind: "heading" | "kv" | "list" | "preview";
  text?: string | null;
  title?: string | null;
  rows?: TraceKvRow[] | null;
  items?: string[] | null;
};

export type TraceStepDisplay = {
  seq?: number | null;
  round?: number | null;
  type: string;
  summary: string;
  blocks: TraceDisplayBlock[];
  elapsed_ms?: number | null;
};

export type MatchTraceDisplay = {
  attachments_enabled?: boolean;
  llm_model?: string | null;
  ocr_model?: string | null;
  vision_model?: string | null;
  image_classify_model?: string | null;
  llm_rounds?: number;
  tool_reads?: number;
  limits?: {
    max_reads?: number;
    max_rounds?: number;
    hit?: string | null;
  } | null;
  steps?: TraceStepDisplay[];
};

/** @deprecated API returns MatchTraceDisplay; alias kept for imports */
export type RuleMatchTrace = MatchTraceDisplay;

export type RuleMatchReplayResult = {
  dry_run: true;
  rule_id: string;
  rule_name: string;
  mail_message_id: string;
  matched: boolean;
  reasoning: string;
  reply_text: string | null;
  sendto_text: string | null;
  sendto_subject: string | null;
  llm_raw_response: string | null;
  match_trace: RuleMatchTrace | null;
  elapsed_ms: number | null;
};

export type RuleLogEntry = {
  id: string;
  rule_id: string | null;
  rule_name: string;
  owner_type: "personal" | "group";
  owner_id: string;
  mail_message_id: string;
  thread_id: string | null;
  matched: boolean;
  action_executed: string | null;
  action_success: boolean | null;
  action_detail: string | null;
  match_trace: RuleMatchTrace | null;
  elapsed_ms: number | null;
  created_at: string;
};
