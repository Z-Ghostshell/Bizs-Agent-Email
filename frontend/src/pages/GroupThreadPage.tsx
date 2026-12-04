import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useUi } from "../contexts/uiContext";
import MessageList from "../components/MessageList";
import ThreadMoreMenu from "../components/ThreadMoreMenu";
import * as api from "../services/api";
import type { MemberOut, MessageOut } from "../types";
import { parseFromAddressHeader } from "../utils/fromAddressHeader";
import { useImpersonation } from "../hooks/useImpersonation";
import { useMailboxUser } from "../hooks/useMailboxUser";
import { useUnread } from "../hooks/useUnread";
import { emitThreadUnread, emitThreadsRefresh } from "../store/unreadContext";

/** Roles that are allowed to reply */
const REPLY_ROLES = new Set(["owner", "manager", "member"]);
/** Owner and manager may delete a group conversation */
const MANAGE_ROLES = new Set(["owner", "manager"]);

const DELETE_CONFIRM_MESSAGE =
  "This conversation will be permanently removed for everyone in this group. Messages sent from the group address are not stored in object storage and cannot be recovered. Inbound mail may appear again if re-synced from storage.";

export default function GroupThreadPage() {
  const { groupId, threadId } = useParams<{
    groupId: string;
    threadId: string;
  }>();
  const { confirm, toast } = useUi();
  const mailboxUser = useMailboxUser();
  const { impersonationKey } = useImpersonation();
  const { refreshUnread } = useUnread();
  const refreshUnreadRef = useRef(refreshUnread);
  refreshUnreadRef.current = refreshUnread;
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [replyFromAddress, setReplyFromAddress] = useState<string | null>(null);
  const [replyFromDisplayName, setReplyFromDisplayName] = useState<
    string | null
  >(null);
  const [myMembership, setMyMembership] = useState<MemberOut | null>(null);
  const [replyText, setReplyText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [unread, setUnread] = useState(false);
  const [togglingUnread, setTogglingUnread] = useState(false);

  useEffect(() => {
    if (!groupId || !threadId || !mailboxUser) return;
    let cancelled = false;
    setUnread(false);
    (async () => {
      try {
        const [out, members] = await Promise.all([
          api.fetchGroupMessages(groupId, threadId),
          api.fetchGroupMembers(groupId),
        ]);
        if (cancelled) return;
        setMessages(out.messages);
        setReplyFromAddress(out.reply_from_address);
        setReplyFromDisplayName(out.reply_from_display_name ?? null);
        const me = members.find((m) => m.user_id === mailboxUser.id) ?? null;
        setMyMembership(me);
        try {
          await api.setGroupThreadReadState(groupId, threadId, false);
          if (cancelled) return;
          emitThreadUnread(threadId, false);
          void refreshUnreadRef.current();
        } catch {
          // reading still works if mark-read fails
        }
      } catch (e) {
        if (!cancelled)
          setError(e instanceof Error ? e.message : "Failed to load");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [groupId, threadId, mailboxUser, impersonationKey]);

  async function onToggleUnread() {
    if (!groupId || !threadId) return;
    const next = !unread;
    setTogglingUnread(true);
    try {
      await api.setGroupThreadReadState(groupId, threadId, next);
      setUnread(next);
      emitThreadUnread(threadId, next);
      void refreshUnreadRef.current();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to update", "error");
    } finally {
      setTogglingUnread(false);
    }
  }

  async function onReply(
    e: FormEvent,
    attachments?: {
      filename: string;
      content_type: string;
      content_base64: string;
    }[],
  ) {
    e.preventDefault();
    if (!groupId || !threadId || !replyText.trim()) return;
    setSending(true);
    setError(null);
    try {
      const msg = await api.replyToGroupThread(
        groupId,
        threadId,
        replyText.trim(),
        attachments,
      );
      setMessages((prev) => [...prev, msg]);
      emitThreadsRefresh();
      setReplyFromAddress((prevHint) => {
        const parsed = parseFromAddressHeader(msg.from_address);
        return parsed.email || prevHint;
      });
      setReplyFromDisplayName(() => {
        const parsed = parseFromAddressHeader(msg.from_address);
        return parsed.displayName;
      });
      setReplyText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Send failed");
    } finally {
      setSending(false);
    }
  }

  async function onDeleteConversation() {
    if (!groupId || !threadId) return;
    const ok = await confirm({
      title: "Delete conversation?",
      message: DELETE_CONFIRM_MESSAGE,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    setDeleting(true);
    setError(null);
    try {
      await api.deleteGroupThread(groupId, threadId);
      toast("Conversation deleted", "success");
      window.location.replace(`/groups/${groupId}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Delete failed";
      toast(msg, "error");
      setError(msg);
    } finally {
      setDeleting(false);
    }
  }

  const threadSubject = useMemo(
    () => messages.find((m) => m.subject)?.subject ?? null,
    [messages],
  );

  if (!groupId || !threadId) {
    return <p className="p-6 text-muted-foreground">Invalid thread</p>;
  }

  const canReply = myMembership ? REPLY_ROLES.has(myMembership.role) : false;
  const canDelete = myMembership ? MANAGE_ROLES.has(myMembership.role) : false;

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3 sm:px-4">
        <Link
          to={`/groups/${groupId}`}
          className="inline-flex h-8 shrink-0 items-center text-sm text-link hover:text-link-hover lg:sr-only"
        >
          ← Group
        </Link>
        <h1 className="flex h-8 min-w-0 flex-1 items-center truncate font-display text-base font-medium leading-none text-heading sm:text-lg">
          {threadSubject ?? ""}
        </h1>
        <ThreadMoreMenu
          unread={unread}
          onToggleUnread={() => void onToggleUnread()}
          onDelete={canDelete ? () => void onDeleteConversation() : undefined}
          disabled={deleting || togglingUnread}
        />
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <MessageList
          messages={messages}
          threadId={threadId}
          groupId={groupId}
          replyText={replyText}
          onReplyChange={setReplyText}
          onReply={onReply}
          sending={sending}
          error={error}
          backLink={`/groups/${groupId}`}
          backLabel=""
          hideBackLink
          readOnly={!canReply}
          replyFromAddress={replyFromAddress}
          replyFromDisplayName={replyFromDisplayName}
          threadSubject={threadSubject}
          showThreadSubject={false}
        />
      </div>
    </div>
  );
}
