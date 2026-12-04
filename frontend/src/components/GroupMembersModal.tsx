import {
  FormEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useState,
} from "react";
import { domainOf, fullEmailFromLocalPart } from "../config";
import { MemberRoleSelect, RoleBadge } from "./MemberRoleSelect";
import * as api from "../services/api";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";
import type { MemberOut } from "../types";

const ROLE_ORDER: Record<string, number> = {
  owner: 3,
  manager: 2,
  member: 1,
  viewer: 0,
};

const ALL_ROLES = ["owner", "manager", "member", "viewer"] as const;

function canManage(actorRole: string, targetRole: string) {
  return (ROLE_ORDER[actorRole] ?? -1) > (ROLE_ORDER[targetRole] ?? -1);
}

export type GroupMembersModalProps = {
  groupId: string;
  groupEmail: string;
  groupName: string | null;
  isOpen: boolean;
  onClose: () => void;
  /** Site admin on `/groups/manage`: use admin member API (no group membership required). */
  useAdminApi?: boolean;
};

export default function GroupMembersModal({
  groupId,
  groupEmail,
  groupName,
  isOpen,
  onClose,
  useAdminApi = false,
}: GroupMembersModalProps) {
  const groupDomain = domainOf(groupEmail);
  const { user } = useAuth();
  const { confirm } = useUi();
  const [members, setMembers] = useState<MemberOut[]>([]);
  const [myRole, setMyRole] = useState<string>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [addEmail, setAddEmail] = useState("");
  const [addRole, setAddRole] = useState<string>("member");
  const [addError, setAddError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const [editingUserId, setEditingUserId] = useState<string | null>(null);
  const [editRole, setEditRole] = useState<string>("member");

  const load = useCallback(async () => {
    if (!groupId || !user) return;
    setLoading(true);
    setError(null);
    try {
      const m = useAdminApi
        ? await api.fetchAdminGroupMembers(groupId)
        : await api.fetchGroupMembers(groupId);
      setMembers(m);
      const me = m.find((mem) => mem.user_id === user.id);
      setMyRole(me?.role ?? "viewer");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [groupId, user, useAdminApi]);

  /** Before paint when opening: avoid one frame of empty list / wrong role (height + content flash). */
  useLayoutEffect(() => {
    if (!isOpen) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    setMembers([]);
    setMyRole("viewer");
    setAddEmail("");
    setAddRole("member");
    setAddError(null);
    setEditingUserId(null);
  }, [isOpen, groupId, useAdminApi]);

  useEffect(() => {
    if (!isOpen || !groupId) return;
    void load();
  }, [isOpen, groupId, load]);

  async function onAddMember(e: FormEvent) {
    e.preventDefault();
    if (!groupId || !addEmail.trim()) return;
    const resolvedEmail = fullEmailFromLocalPart(addEmail, groupDomain);
    if (!resolvedEmail) {
      if (addEmail.trim().toLowerCase().includes("@")) {
        setAddError(
          "Enter only the mailbox name (the part before @). The domain is fixed.",
        );
      } else {
        setAddError("Enter an email name.");
      }
      return;
    }
    setAdding(true);
    setAddError(null);
    try {
      const m = useAdminApi
        ? await api.addAdminGroupMember(groupId, {
            email: resolvedEmail,
            role: addRole,
          })
        : await api.addGroupMember(groupId, {
            email: resolvedEmail,
            role: addRole,
          });
      setMembers((prev) => [...prev, m]);
      setAddEmail("");
      setAddRole("member");
    } catch (err) {
      setAddError(err instanceof Error ? err.message : "Failed to add member");
    } finally {
      setAdding(false);
    }
  }

  async function onRoleChange(userId: string, newRole: string) {
    if (!groupId) return;
    try {
      const updated = useAdminApi
        ? await api.updateAdminGroupMember(groupId, userId, {
            role: newRole,
          })
        : await api.updateGroupMember(groupId, userId, {
            role: newRole,
          });
      setMembers((prev) =>
        prev.map((m) => (m.user_id === userId ? updated : m)),
      );
      setEditingUserId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update role");
    }
  }

  async function onRemove(userId: string) {
    if (!groupId) return;
    const ok = await confirm({
      title: "Remove member",
      message: "Remove this member from the group?",
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    try {
      if (useAdminApi) {
        await api.removeAdminGroupMember(groupId, userId);
      } else {
        await api.removeGroupMember(groupId, userId);
      }
      setMembers((prev) => prev.filter((m) => m.user_id !== userId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove member");
    }
  }

  const canManageMembers =
    useAdminApi || myRole === "owner" || myRole === "manager";
  const effectiveActorRole = useAdminApi ? "owner" : myRole;

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-overlay p-0 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="group-members-title"
      onClick={onClose}
    >
      <div
        className="flex min-h-[min(45dvh,360px)] max-h-[min(92dvh,900px)] w-full max-w-2xl flex-col overflow-hidden rounded-t-xl border border-border bg-card shadow-xl sm:max-h-[90vh] sm:rounded-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="shrink-0 border-b border-border px-4 py-3 sm:px-6 sm:py-4">
          <h2
            id="group-members-title"
            className="text-lg font-semibold text-foreground"
          >
            Members
          </h2>
          {groupName ? (
            <p className="mt-0.5 truncate text-sm text-muted-foreground">
              {groupName}
            </p>
          ) : null}
        </div>

        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-4 sm:px-6">
          {loading ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 py-8">
              <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
              <p className="text-sm text-muted-foreground">Loading members…</p>
            </div>
          ) : (
            <div className="space-y-4">
              {error ? <p className="text-sm text-red-500">{error}</p> : null}

              {canManageMembers && (
                <form
                  onSubmit={onAddMember}
                  className="space-y-3 rounded-xl border border-border bg-secondary/20 p-4"
                >
                  <p className="text-sm font-medium text-foreground">
                    Add a member
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Internal accounts on{" "}
                    <span className="text-foreground">@{groupDomain}</span>:
                    enter the mailbox name only (same domain as this group).
                  </p>
                  {addError && (
                    <p className="text-sm text-red-500">{addError}</p>
                  )}
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-stretch">
                    <div className="flex min-w-0 flex-1 overflow-hidden rounded-lg border border-input-border bg-input focus-within:ring-2 focus-within:ring-ring">
                      <input
                        type="text"
                        inputMode="email"
                        required
                        autoComplete="off"
                        placeholder="e.g. alex"
                        value={addEmail}
                        onChange={(e) => setAddEmail(e.target.value)}
                        aria-label="Mailbox name"
                        className="min-w-0 flex-1 bg-transparent px-3 py-2 text-sm text-foreground focus:outline-none"
                      />
                      <span className="shrink-0 border-l border-input-border bg-secondary px-3 py-2 text-sm text-muted-foreground">
                        @{groupDomain}
                      </span>
                    </div>
                    <MemberRoleSelect
                      className="shrink-0 sm:w-[9.5rem]"
                      value={addRole}
                      onChange={setAddRole}
                      options={ALL_ROLES.filter(
                        (r) =>
                          canManage(effectiveActorRole, r) || r === "viewer",
                      )}
                      aria-label="Role for new member"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={
                      adding || !fullEmailFromLocalPart(addEmail, groupDomain)
                    }
                    className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  >
                    {adding ? "Adding…" : "Add member"}
                  </button>
                </form>
              )}

              <ul className="divide-y divide-divider overflow-hidden rounded-xl border border-border bg-card">
                {members.length === 0 && (
                  <li className="p-6 text-center text-muted-foreground">
                    No members
                  </li>
                )}
                {members.map((m) => {
                  const isMe = m.user_id === user?.id;
                  const isEditing = editingUserId === m.user_id;
                  const actorCanManage =
                    canManageMembers &&
                    canManage(effectiveActorRole, m.role) &&
                    (!isMe || useAdminApi);

                  return (
                    <li
                      key={m.user_id}
                      className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm text-foreground">
                          {m.email}
                          {isMe && (
                            <span className="ml-2 text-xs text-muted-foreground">
                              (you)
                            </span>
                          )}
                        </p>
                        {m.name ? (
                          <p className="truncate text-xs text-muted-foreground">
                            {m.name}
                          </p>
                        ) : null}
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2 sm:justify-end">
                        {isEditing ? (
                          <>
                            <MemberRoleSelect
                              compact
                              value={editRole}
                              onChange={setEditRole}
                              options={ALL_ROLES.filter(
                                (r) =>
                                  canManage(effectiveActorRole, r) ||
                                  r === "viewer",
                              )}
                              aria-label={`Change role for ${m.email}`}
                            />
                            <button
                              type="button"
                              onClick={() => onRoleChange(m.user_id, editRole)}
                              className="text-xs text-link hover:text-link-hover"
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingUserId(null)}
                              className="text-xs text-muted-foreground hover:text-foreground"
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <>
                            <RoleBadge role={m.role} />
                            {actorCanManage && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEditingUserId(m.user_id);
                                    setEditRole(m.role);
                                  }}
                                  className="text-xs text-muted-foreground underline hover:text-foreground"
                                >
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onRemove(m.user_id)}
                                  className="text-xs text-red-500 underline hover:text-red-600"
                                >
                                  Remove
                                </button>
                              </>
                            )}
                          </>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>

        <div className="flex shrink-0 justify-end border-t border-border bg-card px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-6 sm:py-4 sm:pb-4">
          <button
            type="button"
            onClick={onClose}
            className="w-full rounded-lg border border-border px-4 py-2.5 text-sm text-foreground hover:bg-secondary sm:w-auto"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
