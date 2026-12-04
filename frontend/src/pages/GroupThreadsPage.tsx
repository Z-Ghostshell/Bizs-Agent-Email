import { FormEvent, useEffect, useState } from "react";
import {
  Outlet,
  matchPath,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { useUi } from "../contexts/uiContext";
import GroupAliasModal from "../components/GroupAliasModal";
import GroupMembersModal from "../components/GroupMembersModal";
import ThreadList from "../components/ThreadList";
import { useGroups } from "../hooks/useGroups";
import * as api from "../services/api";
import { useImpersonation } from "../hooks/useImpersonation";
import { useMailboxUser } from "../hooks/useMailboxUser";
import { useUnread } from "../hooks/useUnread";
import {
  THREAD_UNREAD_EVENT,
  THREADS_REFRESH_EVENT,
  emitThreadUnread,
  emitThreadsRefresh,
  type ThreadUnreadDetail,
} from "../store/unreadContext";
import type {
  GroupAliasOut,
  GroupOut,
  MemberOut,
  ThreadSummary,
} from "../types";

const GROUP_ROLE_OWNER = "owner";
const GROUP_ROLE_MANAGER = "manager";
const MANAGE_ROLES = new Set([GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER]);

const DELETE_CONFIRM_MESSAGE =
  "This conversation will be permanently removed for everyone in this group. Messages sent from the group address are not stored in object storage and cannot be recovered. Inbound mail may appear again if re-synced from storage.";

/** Right pane when no thread is selected on `/groups/:groupId`. */
export function GroupThreadsPlaceholder() {
  return (
    <div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto overscroll-contain p-8 text-muted-foreground">
      <p className="max-w-xs text-center text-sm leading-relaxed">
        Select a conversation from the list.
      </p>
    </div>
  );
}

export default function GroupThreadsPage() {
  const { groupId } = useParams<{ groupId: string }>();
  const navigate = useNavigate();
  const { confirm, toast } = useUi();
  const { refreshUnread } = useUnread();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const threadMatch = matchPath(
    { path: "/groups/:groupId/:threadId", end: true },
    location.pathname,
  );
  const hasThread = Boolean(threadMatch?.params.threadId);
  const mailboxUser = useMailboxUser();
  const { impersonationKey } = useImpersonation();
  const { refreshGroups } = useGroups();

  const [group, setGroup] = useState<GroupOut | null>(null);
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [groupAliases, setGroupAliases] = useState<GroupAliasOut[]>([]);
  const [members, setMembers] = useState<MemberOut[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyThreadId, setBusyThreadId] = useState<string | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  const [aliasOpen, setAliasOpen] = useState(false);
  const [membersModalOpen, setMembersModalOpen] = useState(
    () => searchParams.get("members") === "1",
  );

  useEffect(() => {
    if (!groupId) return;
    const id = groupId;
    let cancelled = false;
    async function loadPage() {
      try {
        const [g, t, m, aliases] = await Promise.all([
          api.fetchGroup(id),
          api.fetchGroupThreads(id),
          api.fetchGroupMembers(id),
          api.fetchGroupAliases(id),
        ]);
        if (!cancelled) {
          setGroup(g);
          setThreads(t);
          setMembers(m);
          setGroupAliases(aliases);
          setEditName(g.name);
          setEditDescription(g.description ?? "");
          setError(null);
        }
      } catch (e) {
        if (!cancelled)
          setError(e instanceof Error ? e.message : "Failed to load");
      }
    }
    async function loadThreads() {
      try {
        const t = await api.fetchGroupThreads(id);
        if (!cancelled) {
          setThreads(t);
          setError(null);
        }
      } catch (e) {
        if (!cancelled)
          setError(e instanceof Error ? e.message : "Failed to load");
      }
    }
    void loadPage();
    function onThreadsRefresh() {
      void loadThreads();
    }
    window.addEventListener(THREADS_REFRESH_EVENT, onThreadsRefresh);
    return () => {
      cancelled = true;
      window.removeEventListener(THREADS_REFRESH_EVENT, onThreadsRefresh);
    };
  }, [groupId, impersonationKey]);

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

  const myRole = members.find((m) => m.user_id === mailboxUser?.id)?.role;
  const isOwner = myRole === GROUP_ROLE_OWNER;
  const canManageAliases =
    myRole === GROUP_ROLE_OWNER || myRole === GROUP_ROLE_MANAGER;
  const canDelete = myRole ? MANAGE_ROLES.has(myRole) : false;

  async function onToggleUnread(thread: ThreadSummary) {
    if (!groupId) return;
    const next = !thread.unread;
    setBusyThreadId(thread.id);
    try {
      await api.setGroupThreadReadState(groupId, thread.id, next);
      emitThreadUnread(thread.id, next);
      void refreshUnread();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to update", "error");
    } finally {
      setBusyThreadId(null);
    }
  }

  async function onDeleteConversation(thread: ThreadSummary) {
    if (!groupId) return;
    const ok = await confirm({
      title: "Delete conversation?",
      message: DELETE_CONFIRM_MESSAGE,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    setBusyThreadId(thread.id);
    try {
      await api.deleteGroupThread(groupId, thread.id);
      toast("Conversation deleted", "success");
      if (threadMatch?.params.threadId === thread.id) {
        navigate(`/groups/${groupId}`);
      }
      emitThreadsRefresh();
      void refreshUnread();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Delete failed", "error");
    } finally {
      setBusyThreadId(null);
    }
  }

  function openEdit() {
    if (!group) return;
    setAliasOpen(false);
    setMembersModalOpen(false);
    setEditName(group.name);
    setEditDescription(group.description ?? "");
    setEditError(null);
    setEditOpen(true);
  }

  function openAliasModal() {
    setEditOpen(false);
    setMembersModalOpen(false);
    setAliasOpen(true);
  }

  function openMembersModal() {
    setEditOpen(false);
    setAliasOpen(false);
    setMembersModalOpen(true);
  }

  function closeMembersModal() {
    setMembersModalOpen(false);
    if (searchParams.get("members") === "1") {
      const next = new URLSearchParams(searchParams);
      next.delete("members");
      setSearchParams(next, { replace: true });
    }
  }

  async function refreshMembersFromModal() {
    if (!groupId) return;
    try {
      const m = await api.fetchGroupMembers(groupId);
      setMembers(m);
    } catch {
      /* ignore */
    }
  }

  async function onSaveEdit(e: FormEvent) {
    e.preventDefault();
    if (!groupId || !group) return;
    setEditError(null);
    setEditSaving(true);
    try {
      const updated = await api.updateGroup(groupId, {
        name: editName.trim(),
        description: editDescription.trim(),
      });
      setGroup(updated);
      await refreshGroups();
      setEditOpen(false);
    } catch (err) {
      setEditError(
        err instanceof Error ? err.message : "Failed to update group",
      );
    } finally {
      setEditSaving(false);
    }
  }

  if (!groupId)
    return <p className="p-6 text-muted-foreground">Invalid group</p>;

  return (
    <div className="flex min-h-0 w-full min-w-0 flex-1 flex-col overflow-hidden">
      {/* Top strip: group info + actions (align with mailbox alias tab row) */}
      <div className="flex shrink-0 flex-nowrap items-center gap-3 border-b border-strip-border px-4 py-2.5 sm:px-6">
        <div className="min-w-0 flex-1">
          {group ? (
            <>
              <p className="truncate font-display text-lg leading-tight text-heading">
                {group.name}
              </p>
              <p className="truncate text-xs text-muted-foreground">
                {group.email}
              </p>
              {group.description ? (
                <p className="line-clamp-2 text-xs text-muted-foreground">
                  {group.description}
                </p>
              ) : null}
              {!group.is_active && (
                <p className="mt-1 line-clamp-2 rounded-md border border-warning-border bg-warning-bg px-2 py-1 text-[11px] text-warning-fg">
                  Deactivated — no longer receives mail.
                </p>
              )}
            </>
          ) : (
            <p className="text-sm text-muted-foreground">Loading…</p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
          {isOwner && (
            <button
              type="button"
              onClick={openEdit}
              className="rounded-md border border-border px-2.5 py-1.5 text-xs text-foreground hover:bg-secondary sm:text-sm"
            >
              Edit
            </button>
          )}
          {canManageAliases && group?.is_active && (
            <button
              type="button"
              onClick={openAliasModal}
              className="rounded-md border border-border px-2.5 py-1.5 text-xs text-foreground hover:bg-secondary sm:text-sm"
            >
              Aliases
            </button>
          )}
          <button
            type="button"
            onClick={openMembersModal}
            className="rounded-md border border-compose-border px-2.5 py-1.5 text-xs text-link hover:text-link-hover sm:text-sm"
          >
            Members
          </button>
        </div>
      </div>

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
            buildLink={(id) => `/groups/${groupId}/${id}`}
            error={error}
            mailboxBadges={
              group
                ? {
                    primaryEmail: group.email,
                    aliasEmails: groupAliases.map((a) => a.email),
                  }
                : undefined
            }
            threadMenu={{
              onToggleUnread: (thread) => void onToggleUnread(thread),
              onDelete: canDelete
                ? (thread) => void onDeleteConversation(thread)
                : undefined,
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

      {groupId && (
        <GroupAliasModal
          groupId={groupId}
          groupEmail={group?.email ?? ""}
          isOpen={aliasOpen}
          onClose={() => setAliasOpen(false)}
          groupActive={group?.is_active ?? false}
          useAdminApi={false}
        />
      )}

      {groupId && (
        <GroupMembersModal
          groupId={groupId}
          groupEmail={group?.email ?? ""}
          groupName={group?.name ?? null}
          isOpen={membersModalOpen}
          onClose={() => {
            closeMembersModal();
            void refreshMembersFromModal();
          }}
        />
      )}

      {editOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="edit-group-title"
          onClick={() => setEditOpen(false)}
        >
          <div
            className="w-full max-w-md space-y-4 rounded-xl border border-border bg-card p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h2
              id="edit-group-title"
              className="text-lg font-semibold text-foreground"
            >
              Edit group
            </h2>
            <form onSubmit={onSaveEdit} className="space-y-3">
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                  Display name
                </label>
                <input
                  type="text"
                  required
                  maxLength={100}
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                  Description
                </label>
                <textarea
                  rows={3}
                  maxLength={500}
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  className="min-h-[4rem] w-full resize-y rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              {editError && <p className="text-xs text-red-500">{editError}</p>}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEditOpen(false)}
                  className="rounded-lg border border-border px-4 py-2 text-sm text-foreground hover:bg-secondary"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={editSaving || !editName.trim()}
                  className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50"
                >
                  {editSaving ? "Saving…" : "Save"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
