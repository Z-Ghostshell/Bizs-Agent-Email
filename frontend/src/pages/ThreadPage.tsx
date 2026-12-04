import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useUi } from "../contexts/uiContext";
import MessageList from "../components/MessageList";
import ThreadMoreMenu from "../components/ThreadMoreMenu";
import { useUnread } from "../hooks/useUnread";
import * as api from "../services/api";
import { emitThreadUnread, emitThreadsRefresh } from "../store/unreadContext";
import type { MessageOut } from "../types";
import { parseFromAddressHeader } from "../utils/fromAddressHeader";

const DELETE_CONFIRM_MESSAGE =
  "This conversation will be permanently removed from this app. Messages you sent or replied with are not stored in object storage and cannot be recovered. Inbound mail may appear again if re-synced from storage.";

export default function ThreadPage() {
  const { threadId } = useParams<{ threadId: string }>();
  const { confirm, toast } = useUi();
  const { refreshUnread } = useUnread();
  const refreshUnreadRef = useRef(refreshUnread);
  refreshUnreadRef.current = refreshUnread;
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [replyFromAddress, setReplyFromAddress] = useState<string | null>(null);
  const [replyFromDisplayName, setReplyFromDisplayName] = useState<
    string | null
  >(null);
  const [replyText, setReplyText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [unread, setUnread] = useState(false);
  const [togglingUnread, setTogglingUnread] = useState(false);

  useEffect(() => {
    if (!threadId) return;
    let cancelled = false;
    setUnread(false);
    (async () => {
      try {
        const data = await api.fetchMessages(threadId);
        if (cancelled) return;
        setMessages(data.messages);
        setReplyFromAddress(data.reply_from_address);
        setReplyFromDisplayName(data.reply_from_display_name ?? null);
        try {
          await api.setThreadReadState(threadId, false);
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
  }, [threadId]);

  async function onToggleUnread() {
    if (!threadId) return;
    const next = !unread;
    setTogglingUnread(true);
    try {
      await api.setThreadReadState(threadId, next);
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
    if (!threadId || !replyText.trim()) return;
    setSending(true);
    setError(null);
    try {
      const msg = await api.reply(threadId, replyText.trim(), attachments);
      setMessages((prev) => [...prev, msg]);
      emitThreadsRefresh();
      setReplyFromAddress((prevHint) => {
        const fromRaw = msg.from_address;
        const parsed = parseFromAddressHeader(fromRaw);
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
    if (!threadId) return;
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
      await api.deleteThread(threadId);
      toast("Conversation deleted", "success");
      window.location.replace("/mail");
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

  if (!threadId) {
    return <p className="p-6 text-muted-foreground">Invalid thread</p>;
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3 sm:px-4">
        <Link
          to="/mail"
          className="inline-flex h-8 shrink-0 items-center text-sm text-link hover:text-link-hover lg:sr-only"
        >
          ← Inbox
        </Link>
        <h1 className="flex h-8 min-w-0 flex-1 items-center truncate font-display text-base font-medium leading-none text-heading sm:text-lg">
          {threadSubject ?? ""}
        </h1>
        <ThreadMoreMenu
          unread={unread}
          onToggleUnread={() => void onToggleUnread()}
          onDelete={() => void onDeleteConversation()}
          disabled={deleting || togglingUnread}
        />
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <MessageList
          messages={messages}
          threadId={threadId}
          replyText={replyText}
          onReplyChange={setReplyText}
          onReply={onReply}
          sending={sending}
          error={error}
          backLink="/mail"
          backLabel=""
          replyFromAddress={replyFromAddress}
          replyFromDisplayName={replyFromDisplayName}
          hideBackLink
          threadSubject={threadSubject}
          showThreadSubject={false}
        />
      </div>
    </div>
  );
}
