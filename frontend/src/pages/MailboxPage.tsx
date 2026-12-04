import { useEffect, useMemo, useState } from "react";
import { Outlet, matchPath, useLocation, useNavigate } from "react-router-dom";
import { useUi } from "../contexts/uiContext";
import MailboxTabMenu, {
  type MailboxTabKey,
  type MailboxTabOption,
} from "../components/MailboxTabMenu";
import ThreadList from "../components/ThreadList";
import { allTabStyles, mailboxStyleForEmail } from "../mailboxColors";
import { useImpersonation } from "../hooks/useImpersonation";
import { useMailboxUser } from "../hooks/useMailboxUser";
import { useTheme } from "../theme/themeContext";
import { useUnread } from "../hooks/useUnread";
import * as api from "../services/api";
import type { AliasOut, ThreadSummary } from "../types";
import {
  THREAD_UNREAD_EVENT,
  THREADS_REFRESH_EVENT,
  emitThreadUnread,
  emitThreadsRefresh,
  type ThreadUnreadDetail,
} from "../store/unreadContext";
import UnreadBadge from "../components/UnreadBadge";

type TabKey = MailboxTabKey;

const DELETE_CONFIRM_MESSAGE =
  "This conversation will be permanently removed from this app. Messages you sent or replied with are not stored in object storage and cannot be recovered. Inbound mail may appear again if re-synced from storage.";

/** Shown on desktop when no thread is selected (`/mail` index route). */
export function MailInboxPlaceholder() {
  return (
    <div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto overscroll-contain p-8 text-muted-foreground">
      <p className="text-center text-sm max-w-xs leading-relaxed">
        Select a conversation from the list to read messages.
      </p>
    </div>
  );
}

export default function MailboxPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { confirm, toast } = useUi();
  const threadMatch = matchPath(
    { path: "/mail/:threadId", end: true },
    location.pathname,
  );
  const hasThread = Boolean(threadMatch?.params.threadId);
  const mailboxUser = useMailboxUser();
  const { impersonationKey } = useImpersonation();
  const { inboxTotal, byMailbox, refreshUnread } = useUnread();
  const [busyThreadId, setBusyThreadId] = useState<string | null>(null);
  const { theme } = useTheme();
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [aliases, setAliases] = useState<AliasOut[]>([]);
  const [tab, setTab] = useState<TabKey>("all");
  const [error, setError] = useState<string | null>(null);

  const primaryEmail = mailboxUser?.email ?? "";
  const aliasEmails = aliases.map((a) => a.email);
  const showMailboxTabs = aliases.length > 0;

  useEffect(() => {
    setTab("all");
    setError(null);
  }, [impersonationKey]);

  useEffect(() => {
    if (!showMailboxTabs && tab !== "all") {
      setTab("all");
    }
  }, [showMailboxTabs, tab]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const list = await api.fetchMailboxAliases();
        if (!cancelled) setAliases(list);
      } catch {
        if (!cancelled) setAliases([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [impersonationKey]);

  useEffect(() => {
    if (tab === "primary" && !mailboxUser?.email) return;
    let cancelled = false;
    async function loadThreads() {
      try {
        const recipient =
          tab === "all"
            ? undefined
            : tab === "primary"
              ? mailboxUser?.email
              : tab;
        const t = await api.fetchThreads(recipient);
        if (!cancelled) {
          setThreads(t);
          setError(null);
        }
      } catch (e) {
        if (!cancelled)
          setError(e instanceof Error ? e.message : "Failed to load");
      }
    }
    void loadThreads();
    function onThreadsRefresh() {
      void loadThreads();
    }
    window.addEventListener(THREADS_REFRESH_EVENT, onThreadsRefresh);
    return () => {
      cancelled = true;
      window.removeEventListener(THREADS_REFRESH_EVENT, onThreadsRefresh);
    };
  }, [tab, mailboxUser?.email, impersonationKey]);

  useEffect(() => {
    function onUnread(e: Event) {
      const detail = (e as CustomEvent<ThreadUnreadDetail>).detail;
      if (!detail) return;
      setThreads((prev) =>
        prev.map((t) =>
          t.id === detail.threadId ? { ...t, unread: detail.unread } : t,
        ),
      );
    }
    window.addEventListener(THREAD_UNREAD_EVENT, onUnread);
    return () => window.removeEventListener(THREAD_UNREAD_EVENT, onUnread);
  }, []);

  const allStyles = allTabStyles(theme);
  const primaryStyles = primaryEmail
    ? mailboxStyleForEmail(primaryEmail, primaryEmail, aliasEmails, theme)
    : allStyles;

  const tabOptions = useMemo((): MailboxTabOption[] => {
    const options: MailboxTabOption[] = [
      { key: "all", label: "All", styles: allStyles, unreadCount: inboxTotal },
    ];
    if (primaryEmail) {
      options.push({
        key: "primary",
        label: primaryEmail,
        styles: primaryStyles,
        unreadCount: byMailbox[primaryEmail] ?? 0,
      });
    }
    for (const a of aliases) {
      options.push({
        key: a.email,
        label: a.email,
        styles: mailboxStyleForEmail(a.email, primaryEmail, aliasEmails, theme),
        unreadCount: byMailbox[a.email] ?? 0,
      });
    }
    return options;
  }, [
    allStyles,
    primaryStyles,
    primaryEmail,
    aliases,
    aliasEmails,
    theme,
    inboxTotal,
    byMailbox,
  ]);

  const selectTab = (key: TabKey) => {
    setError(null);
    setTab(key);
  };

  async function onToggleUnread(thread: ThreadSummary) {
    const next = !thread.unread;
    setBusyThreadId(thread.id);
    try {
      await api.setThreadReadState(thread.id, next);
      emitThreadUnread(thread.id, next);
      void refreshUnread();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to update", "error");
    } finally {
      setBusyThreadId(null);
    }
  }

  async function onDeleteConversation(thread: ThreadSummary) {
    const ok = await confirm({
      title: "Delete conversation?",
      message: DELETE_CONFIRM_MESSAGE,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    setBusyThreadId(thread.id);
    try {
      await api.deleteThread(thread.id);
      toast("Conversation deleted", "success");
      if (threadMatch?.params.threadId === thread.id) navigate("/mail");
      emitThreadsRefresh();
      void refreshUnread();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Delete failed", "error");
    } finally {
      setBusyThreadId(null);
    }
  }

  return (
    <div className="flex min-h-0 w-full min-w-0 flex-1 flex-col overflow-hidden">
      {showMailboxTabs && (
        <>
          <MailboxTabMenu
            options={tabOptions}
            activeTab={tab}
            onSelect={selectTab}
          />
          <div className="hidden shrink-0 flex-nowrap gap-0 overflow-x-auto overscroll-x-contain border-b border-border [-webkit-overflow-scrolling:touch] [scrollbar-width:none] sm:flex [&::-webkit-scrollbar]:hidden">
            {tabOptions.map((opt) => (
              <TabButton
                key={opt.key}
                active={tab === opt.key}
                onClick={() => selectTab(opt.key)}
                label={opt.label}
                styles={opt.styles}
                unreadCount={opt.unreadCount}
              />
            ))}
          </div>
        </>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden lg:grid-cols-[minmax(260px,400px)_minmax(0,1fr)] lg:gap-0">
        <aside
          className={`min-h-0 min-w-0 overflow-hidden border-border lg:border-r ${
            hasThread
              ? "hidden lg:flex lg:flex-col"
              : "flex flex-col flex-1 lg:flex-none"
          }`}
        >
          <ThreadList
            threads={threads}
            buildLink={(id) => `/mail/${id}`}
            error={error}
            mailboxBadges={
              showMailboxTabs && tab === "all" && primaryEmail
                ? { primaryEmail, aliasEmails }
                : undefined
            }
            threadMenu={{
              onToggleUnread: (thread) => void onToggleUnread(thread),
              onDelete: (thread) => void onDeleteConversation(thread),
              busyId: busyThreadId,
            }}
          />
        </aside>

        <section
          className={`min-h-0 min-w-0 overflow-hidden ${
            hasThread ? "flex flex-col" : "hidden lg:flex lg:flex-col"
          }`}
        >
          <Outlet />
        </section>
      </div>
    </div>
  );
}

function TabButton({
  active,
  onClick,
  label,
  styles,
  unreadCount,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  styles: MailboxTabOption["styles"];
  unreadCount?: number;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex max-w-[min(280px,85vw)] shrink-0 items-center justify-center gap-2 truncate whitespace-nowrap rounded-none px-4 py-3 text-sm leading-snug transition-colors ${
        active ? styles.tabActive : styles.tabIdle
      }`}
      title={label}
    >
      <span className="min-w-0 truncate">{label}</span>
      <UnreadBadge count={unreadCount ?? 0} />
    </button>
  );
}
