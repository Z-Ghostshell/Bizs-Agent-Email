import { FormEvent, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import * as api from "../services/api";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";
import { fullEmailFromLocalPart } from "../config";
import type { AdminUserOut } from "../types";

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-4 space-y-4 sm:p-6">
      <h2 className="text-base font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

const ROLES = ["user", "admin"] as const;

export default function UserAdminPage() {
  const { user: currentUser } = useAuth();
  const { confirm, toast } = useUi();

  const [users, setUsers] = useState<AdminUserOut[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  // create form
  const [newLocalPart, setNewLocalPart] = useState("");
  const [newDomain, setNewDomain] = useState("");
  const [supportedDomains, setSupportedDomains] = useState<string[]>([]);
  const [newPassword, setNewPassword] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState<"user" | "admin">("user");
  const [createSaving, setCreateSaving] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // per-row update state
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [updateError, setUpdateError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [delegatingId, setDelegatingId] = useState<string | null>(null);

  if (currentUser?.role !== "admin") {
    return <Navigate to="/mail" replace />;
  }

  async function loadUsers() {
    try {
      const list = await api.fetchAdminUsers();
      setUsers(list);
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Failed to load users");
    }
  }

  // eslint-disable-next-line react-hooks/rules-of-hooks
  useEffect(() => {
    void loadUsers();
    void api.getConfig().then((cfg) => {
      setSupportedDomains(cfg.supported_domains);
      setNewDomain((prev) => prev || cfg.primary_domain);
    });
  }, []);

  async function onCreateUser(e: FormEvent) {
    e.preventDefault();
    setCreateError(null);
    const email = fullEmailFromLocalPart(newLocalPart, newDomain);
    if (!email) {
      if (newLocalPart.trim().toLowerCase().includes("@")) {
        setCreateError(
          "Enter only the mailbox name (the part before @). Pick a domain below.",
        );
      } else {
        setCreateError("Enter a mailbox name and select a domain.");
      }
      return;
    }
    setCreateSaving(true);
    try {
      await api.createAdminUser({
        email,
        password: newPassword,
        name: newName.trim() || undefined,
        role: newRole,
      });
      setNewLocalPart("");
      setNewPassword("");
      setNewName("");
      setNewRole("user");
      await loadUsers();
    } catch (err) {
      setCreateError(
        err instanceof Error ? err.message : "Failed to create user",
      );
    } finally {
      setCreateSaving(false);
    }
  }

  async function onChangeRole(u: AdminUserOut, role: string) {
    if (u.id === currentUser?.id) return;
    setUpdatingId(u.id);
    setUpdateError(null);
    try {
      const updated = await api.updateAdminUser(u.id, { role });
      setUsers((prev) =>
        prev.map((x) =>
          x.id === updated.id
            ? { ...updated, i_am_delegate: x.i_am_delegate }
            : x,
        ),
      );
    } catch (err) {
      setUpdateError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setUpdatingId(null);
    }
  }

  async function onDeleteUser(u: AdminUserOut) {
    const ok = await confirm({
      title: "Delete user",
      message: `Permanently delete "${u.email}"? This cannot be undone. Members are removed from groups automatically. If this user owns any mail group, deletion will be blocked until those groups are deleted in Group management.`,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    setDeletingId(u.id);
    setUpdateError(null);
    try {
      await api.deleteAdminUser(u.id);
      setUsers((prev) => prev.filter((x) => x.id !== u.id));
    } catch (err) {
      setUpdateError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setDeletingId(null);
    }
  }

  async function onToggleActive(u: AdminUserOut) {
    if (u.id === currentUser?.id) return;
    setUpdatingId(u.id);
    setUpdateError(null);
    try {
      const updated = await api.updateAdminUser(u.id, {
        is_active: !u.is_active,
      });
      setUsers((prev) =>
        prev.map((x) =>
          x.id === updated.id
            ? { ...updated, i_am_delegate: x.i_am_delegate }
            : x,
        ),
      );
    } catch (err) {
      setUpdateError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setUpdatingId(null);
    }
  }

  async function onBecomeDelegate(u: AdminUserOut) {
    if (u.id === currentUser?.id || u.role !== "user" || !u.is_active) return;
    if (u.i_am_delegate) return;
    const ok = await confirm({
      title: "Become delegate",
      message: `Add yourself as a delegate for ${u.email}? You will be able to impersonate this mailbox from the Impersonate control.`,
      confirmLabel: "Become delegate",
    });
    if (!ok) return;
    setDelegatingId(u.id);
    setUpdateError(null);
    try {
      await api.adminDelegateSelf(u.id);
      setUsers((prev) =>
        prev.map((x) => (x.id === u.id ? { ...x, i_am_delegate: true } : x)),
      );
      toast(`You are now a delegate of ${u.email}`, "success");
    } catch (err) {
      setUpdateError(
        err instanceof Error ? err.message : "Failed to become delegate",
      );
    } finally {
      setDelegatingId(null);
    }
  }

  return (
    <div className="mx-auto flex min-h-0 w-full min-w-0 max-w-4xl flex-1 overflow-y-auto overflow-x-hidden px-4 py-4 sm:p-6">
      <div className="w-full min-w-0 space-y-6">
        <div>
          <h1 className="font-display text-xl text-heading sm:text-2xl">
            User management
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Create accounts and manage roles for internal mail users.
          </p>
        </div>

        <Section title="Create user">
          <form onSubmit={onCreateUser} className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="sm:col-span-2">
                <label className="block text-xs uppercase tracking-wide text-label mb-1">
                  Email (local part + domain)
                </label>
                <div className="flex min-w-0 flex-col overflow-hidden rounded-lg border border-input-border bg-input focus-within:ring-2 focus-within:ring-ring sm:flex-row">
                  <input
                    type="text"
                    inputMode="email"
                    required
                    autoComplete="off"
                    placeholder="alice"
                    value={newLocalPart}
                    onChange={(e) => setNewLocalPart(e.target.value)}
                    className="min-w-0 bg-transparent px-3 py-2 text-sm text-foreground focus:outline-none sm:flex-1"
                  />
                  <div className="flex min-w-0 border-t border-input-border sm:border-t-0 sm:border-l">
                    <span className="shrink-0 border-r border-input-border bg-secondary px-2 py-2 text-sm text-muted-foreground sm:border-r-0">
                      @
                    </span>
                    <select
                      value={newDomain}
                      onChange={(e) => setNewDomain(e.target.value)}
                      required
                      className="min-w-0 flex-1 bg-secondary px-2 py-2 text-sm text-foreground focus:outline-none sm:max-w-[10rem]"
                    >
                      {supportedDomains.length === 0 ? (
                        <option value="">Loading…</option>
                      ) : (
                        supportedDomains.map((d) => (
                          <option key={d} value={d}>
                            {d}
                          </option>
                        ))
                      )}
                    </select>
                  </div>
                </div>
              </div>
              <div>
                <label className="block text-xs uppercase tracking-wide text-label mb-1">
                  Password
                </label>
                <input
                  type="password"
                  required
                  minLength={6}
                  autoComplete="new-password"
                  placeholder="min 6 characters"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label className="block text-xs uppercase tracking-wide text-label mb-1">
                  Display name{" "}
                  <span className="text-label normal-case">(optional)</span>
                </label>
                <input
                  type="text"
                  maxLength={80}
                  placeholder="Alice"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  className="w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label className="block text-xs uppercase tracking-wide text-label mb-1">
                  Role
                </label>
                <select
                  value={newRole}
                  onChange={(e) =>
                    setNewRole(e.target.value as "user" | "admin")
                  }
                  className="w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            {createError && (
              <p className="text-red-500 text-xs">{createError}</p>
            )}
            <button
              type="submit"
              disabled={
                createSaving ||
                !fullEmailFromLocalPart(newLocalPart, newDomain) ||
                !newPassword
              }
              className="rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50"
            >
              {createSaving ? "Creating…" : "Create user"}
            </button>
          </form>
        </Section>

        <Section title="Users">
          {loadError && <p className="text-red-500 text-sm">{loadError}</p>}
          {updateError && <p className="text-red-500 text-sm">{updateError}</p>}
          {users.length === 0 && !loadError ? (
            <p className="text-muted-foreground text-sm">No users found.</p>
          ) : (
            <>
              <ul className="space-y-3 md:hidden">
                {users.map((u) => {
                  const isSelf = u.id === currentUser?.id;
                  const isUpdating = updatingId === u.id;
                  const isDeleting = deletingId === u.id;
                  const isDelegating = delegatingId === u.id;
                  const busy = isUpdating || isDeleting || isDelegating;
                  const canBecomeDelegate =
                    !isSelf && u.role === "user" && u.is_active;
                  return (
                    <li
                      key={u.id}
                      className={`rounded-xl border border-border bg-secondary/15 p-4 transition-opacity ${busy ? "opacity-50" : ""}`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <p className="break-words text-sm font-medium text-foreground">
                            {u.email}
                            {isSelf && (
                              <span className="ml-1.5 text-xs font-normal text-link">
                                (you)
                              </span>
                            )}
                          </p>
                          <p className="mt-1 text-sm text-muted-foreground">
                            {u.name || "—"}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={isSelf || isUpdating}
                          onClick={() => onToggleActive(u)}
                          className={`shrink-0 rounded-full border px-2.5 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                            u.is_active
                              ? "border-emerald-700/50 text-emerald-400 hover:bg-emerald-950/40"
                              : "border-border text-muted-foreground hover:bg-secondary"
                          }`}
                        >
                          {u.is_active ? "active" : "inactive"}
                        </button>
                      </div>
                      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
                        <label className="flex items-center gap-2">
                          <span className="uppercase tracking-wide text-label">
                            Role
                          </span>
                          <select
                            value={u.role}
                            disabled={isSelf || isUpdating}
                            onChange={(e) => onChangeRole(u, e.target.value)}
                            className="rounded bg-secondary border border-input-border px-2 py-1 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            {ROLES.map((r) => (
                              <option key={r} value={r}>
                                {r}
                              </option>
                            ))}
                          </select>
                        </label>
                        <span>
                          Joined{" "}
                          {new Date(u.created_at).toLocaleDateString(
                            undefined,
                            {
                              dateStyle: "medium",
                            },
                          )}
                        </span>
                      </div>
                      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-border pt-3">
                        {canBecomeDelegate && (
                          <button
                            type="button"
                            disabled={
                              u.i_am_delegate ||
                              isDelegating ||
                              isUpdating ||
                              isDeleting
                            }
                            onClick={() => void onBecomeDelegate(u)}
                            className="text-xs font-medium text-link hover:underline disabled:cursor-not-allowed disabled:opacity-40 disabled:no-underline"
                          >
                            {u.i_am_delegate
                              ? "Already delegate"
                              : isDelegating
                                ? "Adding…"
                                : "Become delegate"}
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={isSelf || isDeleting || isUpdating}
                          onClick={() => onDeleteUser(u)}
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
                    <tr className="text-left text-xs uppercase tracking-wide text-label border-b border-border">
                      <th className="pb-2 pr-4 font-medium">Email</th>
                      <th className="pb-2 pr-4 font-medium">Name</th>
                      <th className="pb-2 pr-4 font-medium">Role</th>
                      <th className="pb-2 pr-4 font-medium">Status</th>
                      <th className="pb-2 pr-4 font-medium">Joined</th>
                      <th className="pb-2 font-medium">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-divider">
                    {users.map((u) => {
                      const isSelf = u.id === currentUser?.id;
                      const isUpdating = updatingId === u.id;
                      const isDeleting = deletingId === u.id;
                      const isDelegating = delegatingId === u.id;
                      const canBecomeDelegate =
                        !isSelf && u.role === "user" && u.is_active;
                      return (
                        <tr
                          key={u.id}
                          className={`transition-opacity ${isUpdating || isDeleting || isDelegating ? "opacity-50" : ""}`}
                        >
                          <td className="py-3 pr-4 text-foreground truncate max-w-[200px]">
                            {u.email}
                            {isSelf && (
                              <span className="ml-1.5 text-xs text-link">
                                (you)
                              </span>
                            )}
                          </td>
                          <td className="py-3 pr-4 text-muted-foreground truncate max-w-[140px]">
                            {u.name || "—"}
                          </td>
                          <td className="py-3 pr-4">
                            <select
                              value={u.role}
                              disabled={isSelf || isUpdating}
                              onChange={(e) => onChangeRole(u, e.target.value)}
                              className="rounded bg-secondary border border-input-border px-2 py-1 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40 disabled:cursor-not-allowed"
                            >
                              {ROLES.map((r) => (
                                <option key={r} value={r}>
                                  {r}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td className="py-3 pr-4">
                            <button
                              type="button"
                              disabled={isSelf || isUpdating}
                              onClick={() => onToggleActive(u)}
                              className={`text-xs px-2 py-0.5 rounded-full border transition-colors disabled:opacity-40 disabled:cursor-not-allowed ${
                                u.is_active
                                  ? "border-emerald-700/50 text-emerald-400 hover:bg-emerald-950/40"
                                  : "border-border text-muted-foreground hover:bg-secondary"
                              }`}
                            >
                              {u.is_active ? "active" : "inactive"}
                            </button>
                          </td>
                          <td className="py-3 pr-4 text-muted-foreground text-xs whitespace-nowrap">
                            {new Date(u.created_at).toLocaleDateString()}
                          </td>
                          <td className="py-3">
                            <div className="flex flex-wrap items-center gap-3">
                              {canBecomeDelegate && (
                                <button
                                  type="button"
                                  disabled={
                                    u.i_am_delegate ||
                                    isDelegating ||
                                    isUpdating ||
                                    isDeleting
                                  }
                                  onClick={() => void onBecomeDelegate(u)}
                                  className="text-xs text-link hover:underline disabled:cursor-not-allowed disabled:opacity-40 disabled:no-underline"
                                >
                                  {u.i_am_delegate
                                    ? "Already delegate"
                                    : isDelegating
                                      ? "Adding…"
                                      : "Become delegate"}
                                </button>
                              )}
                              <button
                                type="button"
                                disabled={isSelf || isDeleting || isUpdating}
                                onClick={() => onDeleteUser(u)}
                                className="text-xs text-red-500 hover:text-red-600 disabled:opacity-40 disabled:cursor-not-allowed"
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
      </div>
    </div>
  );
}
