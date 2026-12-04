import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link, Navigate } from "react-router-dom";
import GroupAliasModal from "../components/GroupAliasModal";
import GroupMembersModal from "../components/GroupMembersModal";
import * as api from "../services/api";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";
import { useGroups } from "../hooks/useGroups";
import { domainOf, fullEmailFromLocalPart } from "../config";
import type { AdminUserOut, GroupOut } from "../types";

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-3 rounded-xl border border-border bg-card p-4 sm:space-y-4 sm:p-6">
      <h2 className="text-base font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

const MEMBER_ROLE = "member";

export default function GroupAdminPage() {
  const { user } = useAuth();
  const { confirm, toast } = useUi();
  const { refreshGroups } = useGroups();

  const [groups, setGroups] = useState<GroupOut[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [createSaving, setCreateSaving] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [allUsers, setAllUsers] = useState<AdminUserOut[] | null>(null);
  const [usersLoadError, setUsersLoadError] = useState<string | null>(null);
  const [selectedMembers, setSelectedMembers] = useState<AdminUserOut[]>([]);

  // per-row state
  const [actionError, setActionError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);

  // edit modal
  const [editGroup, setEditGroup] = useState<GroupOut | null>(null);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  const [aliasModalGroup, setAliasModalGroup] = useState<GroupOut | null>(null);
  const [membersModalGroup, setMembersModalGroup] = useState<GroupOut | null>(
    null,
  );

  async function loadGroups() {
    try {
      const list = await api.fetchAdminGroups();
      setGroups(list);
      setLoadError(null);
    } catch (err) {
      setLoadError(
        err instanceof Error ? err.message : "Failed to load groups",
      );
    }
  }

  const adminDomain = user?.email ? domainOf(user.email) : "";

  const availableUsers = useMemo(() => {
    if (!allUsers || !user || !adminDomain) return [];
    const selectedIds = new Set(selectedMembers.map((m) => m.id));
    return allUsers
      .filter(
        (u) =>
          u.id !== user.id &&
          !selectedIds.has(u.id) &&
          domainOf(u.email) === adminDomain,
      )
      .slice()
      .sort((a, b) => a.email.localeCompare(b.email));
  }, [allUsers, user, selectedMembers, adminDomain]);

  useEffect(() => {
    if (user?.role !== "admin") return;
    void loadGroups();
  }, [user?.role]);

  async function loadUsersForModal() {
    setUsersLoadError(null);
    setAllUsers(null);
    try {
      const list = await api.fetchAdminUsers();
      setAllUsers(list.filter((u) => u.is_active));
    } catch (e) {
      setUsersLoadError(
        e instanceof Error ? e.message : "Failed to load users",
      );
      setAllUsers([]);
    }
  }

  function openCreateModal() {
    setNewEmail("");
    setNewName("");
    setNewDescription("");
    setCreateError(null);
    setSelectedMembers([]);
    setCreateModalOpen(true);
    void loadUsersForModal();
  }

  function closeCreateModal() {
    if (createSaving) return;
    setCreateModalOpen(false);
    setAllUsers(null);
    setSelectedMembers([]);
    setUsersLoadError(null);
  }

  if (user?.role !== "admin") {
    return <Navigate to="/mail" replace />;
  }

  function addMemberToSelection(u: AdminUserOut) {
    setSelectedMembers((prev) =>
      [...prev, u].sort((a, b) => a.email.localeCompare(b.email)),
    );
  }

  function removeMemberFromSelection(u: AdminUserOut) {
    setSelectedMembers((prev) => prev.filter((x) => x.id !== u.id));
  }

  async function onCreateGroup(e: FormEvent) {
    e.preventDefault();
    setCreateError(null);
    const resolvedEmail = fullEmailFromLocalPart(newEmail, adminDomain);
    if (!resolvedEmail) {
      if (newEmail.trim().toLowerCase().includes("@")) {
        setCreateError(
          "Enter only the mailbox name (the part before @). The domain is fixed.",
        );
      } else {
        setCreateError("Enter a group address name.");
      }
      return;
    }
    setCreateSaving(true);
    try {
      const g = await api.createAdminGroup({
        email: resolvedEmail,
        name: newName.trim(),
        description: newDescription.trim() || undefined,
      });
      const failures: string[] = [];
      for (const m of selectedMembers) {
        try {
          await api.addGroupMember(g.id, {
            email: m.email,
            role: MEMBER_ROLE,
          });
        } catch (err) {
          failures.push(
            m.email + (err instanceof Error ? `: ${err.message}` : ": failed"),
          );
        }
      }
      setGroups((prev) => [...prev, g]);
      await refreshGroups();
      closeCreateModal();
      if (failures.length > 0) {
        toast(
          `Group created. Some members could not be added: ${failures.join("; ")}`,
          "error",
        );
      } else {
        toast("Group created", "success");
      }
    } catch (err) {
      setCreateError(
        err instanceof Error ? err.message : "Failed to create group",
      );
    } finally {
      setCreateSaving(false);
    }
  }

  async function onToggleActive(g: GroupOut) {
    setTogglingId(g.id);
    setActionError(null);
    try {
      const updated = await api.updateAdminGroup(g.id, {
        is_active: !g.is_active,
      });
      setGroups((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      await refreshGroups();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setTogglingId(null);
    }
  }

  async function onDeleteGroup(g: GroupOut) {
    const ok = await confirm({
      title: "Delete group",
      message: `Permanently delete "${g.name}" (${g.email})? All group threads and messages will be detached. This cannot be undone.`,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    setDeletingId(g.id);
    setActionError(null);
    try {
      await api.deleteAdminGroup(g.id);
      setGroups((prev) => prev.filter((x) => x.id !== g.id));
      await refreshGroups();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setDeletingId(null);
    }
  }

  function openEdit(g: GroupOut) {
    setAliasModalGroup(null);
    setMembersModalGroup(null);
    setEditGroup(g);
    setEditName(g.name);
    setEditDescription(g.description ?? "");
    setEditError(null);
  }

  async function onSaveEdit(e: FormEvent) {
    e.preventDefault();
    if (!editGroup) return;
    setEditError(null);
    setEditSaving(true);
    try {
      const updated = await api.updateAdminGroup(editGroup.id, {
        name: editName.trim(),
        description: editDescription.trim() || null,
      });
      setGroups((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      await refreshGroups();
      setEditGroup(null);
    } catch (err) {
      setEditError(
        err instanceof Error ? err.message : "Failed to update group",
      );
    } finally {
      setEditSaving(false);
    }
  }

  return (
    <div className="mx-auto flex min-h-0 w-full min-w-0 max-w-4xl flex-1 overflow-y-auto px-4 py-4 sm:p-6">
      <div className="w-full min-w-0 space-y-6">
        <div>
          <h1 className="font-display text-xl text-heading sm:text-2xl">
            Group management
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Create and manage shared inbox addresses for the organisation.
          </p>
        </div>

        <Section title="Create group">
          <p className="text-sm text-muted-foreground">
            Add a shared inbox and optionally invite members in one step.
          </p>
          <button
            type="button"
            onClick={openCreateModal}
            className="rounded-lg border border-border bg-secondary/50 px-4 py-2 text-sm font-medium text-foreground hover:bg-secondary"
          >
            Create group…
          </button>
        </Section>

        {createModalOpen && (
          <div
            className="fixed inset-0 z-50 flex items-end justify-center bg-overlay p-0 sm:items-center sm:p-4"
            role="dialog"
            aria-modal="true"
            aria-labelledby="create-group-title"
            onClick={closeCreateModal}
          >
            <div
              className="flex max-h-[min(92dvh,900px)] w-full max-w-3xl flex-col overflow-hidden rounded-t-xl border border-border bg-card shadow-xl sm:max-h-[90vh] sm:rounded-xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="border-b border-border px-4 py-3 sm:px-6 sm:py-4">
                <h2
                  id="create-group-title"
                  className="text-lg font-semibold text-foreground"
                >
                  Create group
                </h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  You will be the owner. Add other accounts as members below.
                </p>
              </div>
              <form
                onSubmit={onCreateGroup}
                className="flex min-h-0 flex-1 flex-col overflow-hidden"
              >
                <div className="space-y-4 overflow-y-auto px-4 py-4 sm:px-6">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="sm:col-span-2">
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Group address (local part only)
                      </label>
                      <p className="mb-2 text-xs text-muted-foreground">
                        Same domain as your account (
                        <span className="text-foreground">@{adminDomain}</span>
                        ).
                      </p>
                      <div className="flex min-w-0 overflow-hidden rounded-lg border border-input-border bg-input focus-within:ring-2 focus-within:ring-ring">
                        <input
                          type="text"
                          inputMode="email"
                          required
                          autoComplete="off"
                          placeholder="e.g. support"
                          value={newEmail}
                          onChange={(e) => setNewEmail(e.target.value)}
                          className="min-w-0 flex-1 bg-transparent px-3 py-2 text-sm text-foreground focus:outline-none"
                        />
                        <span className="shrink-0 border-l border-input-border bg-secondary px-3 py-2 text-sm text-muted-foreground">
                          @{adminDomain}
                        </span>
                      </div>
                    </div>
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Display name
                      </label>
                      <input
                        type="text"
                        required
                        maxLength={100}
                        placeholder="Support"
                        value={newName}
                        onChange={(e) => setNewName(e.target.value)}
                        className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Description{" "}
                        <span className="normal-case text-label">
                          (optional)
                        </span>
                      </label>
                      <textarea
                        rows={2}
                        maxLength={500}
                        placeholder="What this inbox is for"
                        value={newDescription}
                        onChange={(e) => setNewDescription(e.target.value)}
                        className="min-h-[2.5rem] w-full resize-y rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                      />
                    </div>
                  </div>

                  <div>
                    <p className="mb-2 text-xs font-medium uppercase tracking-wide text-label">
                      Members
                    </p>
                    <div className="grid min-h-0 grid-cols-1 gap-3 md:grid-cols-2 md:min-h-[200px]">
                      <div className="flex min-h-0 flex-col rounded-lg border border-border bg-secondary/20">
                        <div className="border-b border-border px-3 py-2 text-xs font-medium text-muted-foreground">
                          Available users
                        </div>
                        <div className="min-h-[120px] max-h-[40vh] flex-1 overflow-y-auto p-2 md:min-h-[160px] md:max-h-none">
                          {allUsers === null ? (
                            <p className="px-2 py-4 text-center text-sm text-muted-foreground">
                              Loading users…
                            </p>
                          ) : usersLoadError ? (
                            <p className="px-2 py-2 text-xs text-red-500">
                              {usersLoadError}
                            </p>
                          ) : availableUsers.length === 0 ? (
                            <p className="px-2 py-4 text-center text-sm text-muted-foreground">
                              No users to add.
                            </p>
                          ) : (
                            <ul className="space-y-1">
                              {availableUsers.map((u) => (
                                <li
                                  key={u.id}
                                  className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 hover:bg-secondary/80"
                                >
                                  <span className="min-w-0 truncate text-sm text-foreground">
                                    {u.email}
                                    {u.name ? (
                                      <span className="text-muted-foreground">
                                        {" "}
                                        · {u.name}
                                      </span>
                                    ) : null}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => addMemberToSelection(u)}
                                    className="shrink-0 text-xs font-medium text-link hover:text-link-hover"
                                  >
                                    Add
                                  </button>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      </div>
                      <div className="flex min-h-0 flex-col rounded-lg border border-border bg-secondary/20">
                        <div className="border-b border-border px-3 py-2 text-xs font-medium text-muted-foreground">
                          Selected for this group
                        </div>
                        <div className="min-h-[120px] max-h-[40vh] flex-1 overflow-y-auto p-2 md:min-h-[160px] md:max-h-none">
                          <div className="mb-2 rounded-md border border-dashed border-border px-2 py-1.5 text-xs text-muted-foreground">
                            <span className="font-medium text-foreground">
                              {user?.email ?? "You"}
                            </span>{" "}
                            — owner (you)
                          </div>
                          {selectedMembers.length === 0 ? (
                            <p className="px-2 py-2 text-sm text-muted-foreground">
                              No extra members yet. Tap{" "}
                              <span className="font-medium text-foreground">
                                Add
                              </span>{" "}
                              next to a user in the list above.
                            </p>
                          ) : (
                            <ul className="space-y-1">
                              {selectedMembers.map((u) => (
                                <li
                                  key={u.id}
                                  className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 hover:bg-secondary/80"
                                >
                                  <span className="min-w-0 truncate text-sm text-foreground">
                                    {u.email}
                                    <span className="text-muted-foreground">
                                      {" "}
                                      · member
                                    </span>
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => removeMemberFromSelection(u)}
                                    className="shrink-0 text-xs text-red-500 hover:text-red-600"
                                  >
                                    Remove
                                  </button>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>

                  {createError && (
                    <p className="text-xs text-red-500">{createError}</p>
                  )}
                </div>
                <div className="flex flex-col-reverse gap-2 border-t border-border bg-card px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:flex-row sm:justify-end sm:px-6 sm:py-4 sm:pb-4">
                  <button
                    type="button"
                    onClick={closeCreateModal}
                    disabled={createSaving}
                    className="w-full rounded-lg border border-border px-4 py-2.5 text-sm text-foreground hover:bg-secondary disabled:opacity-50 sm:w-auto"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={
                      createSaving ||
                      !newName.trim() ||
                      !fullEmailFromLocalPart(newEmail, adminDomain)
                    }
                    className="w-full rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50 sm:w-auto"
                  >
                    {createSaving ? "Creating…" : "Create group"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}

        <Section title="Groups">
          {loadError && <p className="text-red-500 text-sm">{loadError}</p>}
          {actionError && <p className="text-red-500 text-sm">{actionError}</p>}
          {groups.length === 0 && !loadError ? (
            <p className="text-muted-foreground text-sm">No groups found.</p>
          ) : (
            <>
              <ul className="space-y-3 md:hidden">
                {groups.map((g) => {
                  const isDeleting = deletingId === g.id;
                  const isToggling = togglingId === g.id;
                  const busy = isDeleting || isToggling;
                  return (
                    <li
                      key={g.id}
                      className={`rounded-xl border border-border bg-secondary/15 p-4 transition-opacity ${busy ? "opacity-50" : ""}`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <Link
                            to={`/groups/${g.id}`}
                            className="break-words text-sm font-medium text-foreground hover:text-link-hover"
                          >
                            {g.email}
                          </Link>
                          <p className="mt-1 text-sm text-muted-foreground">
                            {g.name}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={isToggling || isDeleting}
                          onClick={() => onToggleActive(g)}
                          className={`shrink-0 rounded-full border px-2.5 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                            g.is_active
                              ? "border-emerald-700/50 text-emerald-400 hover:bg-emerald-950/40"
                              : "border-border text-muted-foreground hover:bg-secondary"
                          }`}
                        >
                          {g.is_active ? "active" : "inactive"}
                        </button>
                      </div>
                      <p className="mt-2 text-xs text-muted-foreground">
                        Created{" "}
                        {new Date(g.created_at).toLocaleDateString(undefined, {
                          dateStyle: "medium",
                        })}
                      </p>
                      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2 border-t border-border pt-3">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => openEdit(g)}
                          className="text-xs font-medium text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            setEditGroup(null);
                            setMembersModalGroup(null);
                            setAliasModalGroup(g);
                          }}
                          className="text-xs font-medium text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          Aliases
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            setEditGroup(null);
                            setAliasModalGroup(null);
                            setMembersModalGroup(g);
                          }}
                          className="text-xs font-medium text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          Members
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => onDeleteGroup(g)}
                          className="text-xs font-medium text-red-500 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {isDeleting ? "Deleting…" : "Delete"}
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
              <div className="hidden overflow-x-auto md:block">
                <table className="w-full min-w-[640px] text-sm">
                  <thead>
                    <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-label">
                      <th className="pb-2 pr-4 font-medium">Address</th>
                      <th className="pb-2 pr-4 font-medium">Name</th>
                      <th className="pb-2 pr-4 font-medium">Status</th>
                      <th className="pb-2 pr-4 font-medium">Created</th>
                      <th className="pb-2 font-medium">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-divider">
                    {groups.map((g) => {
                      const isDeleting = deletingId === g.id;
                      const isToggling = togglingId === g.id;
                      return (
                        <tr
                          key={g.id}
                          className={`transition-opacity ${isDeleting || isToggling ? "opacity-50" : ""}`}
                        >
                          <td className="max-w-[200px] truncate py-3 pr-4 text-foreground">
                            <Link
                              to={`/groups/${g.id}`}
                              className="transition-colors hover:text-link-hover"
                            >
                              {g.email}
                            </Link>
                          </td>
                          <td className="max-w-[140px] truncate py-3 pr-4 text-muted-foreground">
                            {g.name}
                          </td>
                          <td className="py-3 pr-4">
                            <button
                              type="button"
                              disabled={isToggling || isDeleting}
                              onClick={() => onToggleActive(g)}
                              className={`rounded-full border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                                g.is_active
                                  ? "border-emerald-700/50 text-emerald-400 hover:bg-emerald-950/40"
                                  : "border-border text-muted-foreground hover:bg-secondary"
                              }`}
                            >
                              {g.is_active ? "active" : "inactive"}
                            </button>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-muted-foreground">
                            {new Date(g.created_at).toLocaleDateString()}
                          </td>
                          <td className="py-3">
                            <div className="flex flex-wrap items-center gap-3">
                              <button
                                type="button"
                                disabled={isDeleting || isToggling}
                                onClick={() => openEdit(g)}
                                className="text-xs text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                Edit
                              </button>
                              <button
                                type="button"
                                disabled={isDeleting || isToggling}
                                onClick={() => {
                                  setEditGroup(null);
                                  setMembersModalGroup(null);
                                  setAliasModalGroup(g);
                                }}
                                className="text-xs text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                Aliases
                              </button>
                              <button
                                type="button"
                                disabled={isDeleting || isToggling}
                                onClick={() => {
                                  setEditGroup(null);
                                  setAliasModalGroup(null);
                                  setMembersModalGroup(g);
                                }}
                                className="text-xs text-link hover:text-link-hover disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                Members
                              </button>
                              <button
                                type="button"
                                disabled={isDeleting || isToggling}
                                onClick={() => onDeleteGroup(g)}
                                className="text-xs text-red-500 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                {isDeleting ? "Deleting…" : "Delete"}
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Section>

        {aliasModalGroup && (
          <GroupAliasModal
            groupId={aliasModalGroup.id}
            groupEmail={aliasModalGroup.email}
            isOpen
            onClose={() => setAliasModalGroup(null)}
            groupActive={aliasModalGroup.is_active}
            useAdminApi
          />
        )}

        {membersModalGroup && (
          <GroupMembersModal
            groupId={membersModalGroup.id}
            groupEmail={membersModalGroup.email}
            groupName={membersModalGroup.name}
            isOpen
            onClose={() => setMembersModalGroup(null)}
            useAdminApi
          />
        )}

        {/* Edit group modal */}
        {editGroup && (
          <div
            className="fixed inset-0 z-50 flex items-end justify-center bg-overlay p-0 sm:items-center sm:p-4"
            role="dialog"
            aria-modal="true"
            aria-labelledby="edit-group-title"
            onClick={() => setEditGroup(null)}
          >
            <div
              className="max-h-[min(92dvh,900px)] w-full max-w-md space-y-4 overflow-y-auto rounded-t-xl border border-border bg-card p-4 shadow-xl sm:max-h-[90vh] sm:rounded-xl sm:p-6"
              onClick={(e) => e.stopPropagation()}
            >
              <h2
                id="edit-group-title"
                className="text-lg font-semibold text-foreground"
              >
                Edit group
              </h2>
              <p className="text-xs text-muted-foreground">{editGroup.email}</p>
              <form onSubmit={onSaveEdit} className="space-y-3">
                <div>
                  <label className="block text-xs uppercase tracking-wide text-label mb-1">
                    Display name
                  </label>
                  <input
                    type="text"
                    required
                    maxLength={100}
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    className="w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                  />
                </div>
                <div>
                  <label className="block text-xs uppercase tracking-wide text-label mb-1">
                    Description
                  </label>
                  <textarea
                    rows={3}
                    maxLength={500}
                    value={editDescription}
                    onChange={(e) => setEditDescription(e.target.value)}
                    className="w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring resize-y min-h-[4rem]"
                  />
                </div>
                {editError && (
                  <p className="text-red-500 text-xs">{editError}</p>
                )}
                <div className="flex flex-col-reverse gap-2 pt-2 sm:flex-row sm:justify-end">
                  <button
                    type="button"
                    onClick={() => setEditGroup(null)}
                    className="w-full rounded-lg border border-border px-4 py-2.5 text-sm text-foreground hover:bg-secondary sm:w-auto"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={editSaving || !editName.trim()}
                    className="w-full rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50 sm:w-auto"
                  >
                    {editSaving ? "Saving…" : "Save"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
