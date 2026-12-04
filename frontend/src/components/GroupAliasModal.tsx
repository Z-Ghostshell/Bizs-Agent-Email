import { FormEvent, useEffect, useRef, useState } from "react";
import * as api from "../services/api";
import { useUi } from "../contexts/uiContext";
import { domainOf, fullEmailFromLocalPart } from "../config";
import type { GroupAliasOut } from "../types";

/** Split for display: local part vs "@domain" (domain shown muted, like personal aliases). */
function splitAliasEmailForDisplay(email: string): {
  local: string;
  atDomain: string;
} {
  const i = email.indexOf("@");
  if (i < 0) return { local: email, atDomain: "" };
  return { local: email.slice(0, i), atDomain: email.slice(i) };
}

function GroupAliasDisplayNameInput({
  groupId,
  alias,
  useAdminApi,
  onSaved,
}: {
  groupId: string;
  alias: GroupAliasOut;
  useAdminApi: boolean;
  onSaved: (row: GroupAliasOut) => void;
}) {
  const [value, setValue] = useState(alias.display_name ?? "");
  const [saving, setSaving] = useState(false);
  const [showSaved, setShowSaved] = useState(false);
  const savedClearRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setValue(alias.display_name ?? "");
  }, [alias.display_name, alias.id]);

  useEffect(() => {
    return () => {
      if (savedClearRef.current) clearTimeout(savedClearRef.current);
    };
  }, []);

  async function save() {
    const next = value.trim() === "" ? null : value.trim();
    const prev = alias.display_name ?? null;
    if (next === prev) return;
    setSaving(true);
    try {
      const row = useAdminApi
        ? await api.updateAdminGroupAlias(groupId, alias.id, {
            display_name: next,
          })
        : await api.updateGroupAlias(groupId, alias.id, {
            display_name: next,
          });
      onSaved(row);
      if (savedClearRef.current) clearTimeout(savedClearRef.current);
      setShowSaved(true);
      savedClearRef.current = setTimeout(() => {
        setShowSaved(false);
        savedClearRef.current = null;
      }, 2200);
    } catch {
      setValue(alias.display_name ?? "");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-1 items-center gap-1.5">
      <input
        type="text"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={() => void save()}
        disabled={saving}
        placeholder="Display name (optional)"
        aria-label={`Display name for ${alias.email}`}
        className="min-w-0 w-full rounded-md border border-input-border bg-input px-2 py-1.5 text-sm text-foreground placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
      />
      <span
        className="shrink-0 w-11 text-right text-[11px] leading-none text-success-fg tabular-nums"
        aria-live="polite"
      >
        {showSaved ? "Saved" : "\u00a0"}
      </span>
    </div>
  );
}

export type GroupAliasModalProps = {
  groupId: string;
  groupEmail: string;
  isOpen: boolean;
  onClose: () => void;
  /** When false, list is read-only (no add/remove). */
  groupActive: boolean;
  useAdminApi: boolean;
};

export default function GroupAliasModal({
  groupId,
  groupEmail,
  isOpen,
  onClose,
  groupActive,
  useAdminApi,
}: GroupAliasModalProps) {
  const { confirm, toast } = useUi();
  const [groupAliases, setGroupAliases] = useState<GroupAliasOut[] | null>(
    null,
  );
  const [aliasInput, setAliasInput] = useState("");
  const [newAliasDisplayName, setNewAliasDisplayName] = useState("");
  const [aliasError, setAliasError] = useState<string | null>(null);
  const [aliasSaving, setAliasSaving] = useState(false);
  const [aliasLoading, setAliasLoading] = useState(false);

  useEffect(() => {
    if (!isOpen || !groupId) return;
    let cancelled = false;
    setAliasError(null);
    setAliasInput("");
    setNewAliasDisplayName("");
    setAliasLoading(true);
    setGroupAliases(null);
    (async () => {
      try {
        const list = useAdminApi
          ? await api.fetchAdminGroupAliases(groupId)
          : await api.fetchGroupAliases(groupId);
        if (!cancelled) {
          setGroupAliases(
            [...list].sort((a, b) => a.email.localeCompare(b.email)),
          );
        }
      } catch (e) {
        if (!cancelled) {
          setGroupAliases([]);
          setAliasError(
            e instanceof Error ? e.message : "Failed to load aliases",
          );
        }
      } finally {
        if (!cancelled) setAliasLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isOpen, groupId, useAdminApi]);

  async function onAddGroupAlias(e: FormEvent) {
    e.preventDefault();
    if (!groupId || !groupActive) return;
    setAliasError(null);
    const full = fullEmailFromLocalPart(aliasInput, groupDomain);
    if (!full) {
      if (aliasInput.trim().toLowerCase().includes("@")) {
        setAliasError(
          "Enter only the mailbox name (the part before @). The domain is fixed.",
        );
      } else {
        setAliasError("Enter a mailbox name.");
      }
      return;
    }
    setAliasSaving(true);
    try {
      const opts = { display_name: newAliasDisplayName.trim() || null };
      const row = useAdminApi
        ? await api.createAdminGroupAlias(groupId, full, opts)
        : await api.createGroupAlias(groupId, full, opts);
      setGroupAliases((prev) =>
        [...(prev ?? []), row].sort((a, b) => a.email.localeCompare(b.email)),
      );
      setAliasInput("");
      setNewAliasDisplayName("");
      toast("Alias added", "success");
    } catch (err) {
      setAliasError(err instanceof Error ? err.message : "Failed to add alias");
    } finally {
      setAliasSaving(false);
    }
  }

  async function onRemoveGroupAlias(a: GroupAliasOut) {
    if (!groupId || !groupActive) return;
    const ok = await confirm({
      title: "Remove alias",
      message: `Remove ${a.email}? New mail to this address will no longer be routed to this group after the allowlist updates.`,
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    try {
      if (useAdminApi) {
        await api.deleteAdminGroupAlias(groupId, a.id);
      } else {
        await api.deleteGroupAlias(groupId, a.id);
      }
      setGroupAliases((prev) => (prev ?? []).filter((x) => x.id !== a.id));
      toast("Alias removed", "success");
    } catch (err) {
      setAliasError(
        err instanceof Error ? err.message : "Failed to remove alias",
      );
    }
  }

  if (!isOpen) return null;

  const groupDomain = domainOf(groupEmail);
  const primaryDisplay = splitAliasEmailForDisplay(groupEmail);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="group-alias-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md space-y-4 rounded-xl border border-border bg-card p-6 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <h2
          id="group-alias-title"
          className="text-lg font-semibold text-foreground"
        >
          Group email aliases
        </h2>
        <p className="text-xs text-muted-foreground">
          Primary:{" "}
          <span className="break-all">
            <span className="font-medium text-foreground">
              {primaryDisplay.local}
            </span>
            {primaryDisplay.atDomain ? (
              <span className="text-muted-foreground">
                {primaryDisplay.atDomain}
              </span>
            ) : null}
          </span>
        </p>
        {!groupActive && (
          <p className="rounded-md border border-warning-border bg-warning-bg px-2 py-1.5 text-[11px] text-warning-fg">
            Group is inactive — aliases are listed for reference only; add and
            remove are disabled.
          </p>
        )}
        <p className="text-xs text-muted-foreground">
          Extra addresses that deliver to this group. Enter the mailbox name
          only; the domain is fixed (same as your personal aliases).
        </p>
        <form onSubmit={onAddGroupAlias} className="space-y-3">
          <div>
            <label className="mb-1 block text-xs uppercase tracking-wide text-label">
              New alias (local part only)
            </label>
            <div className="flex flex-wrap items-stretch gap-2">
              <div className="flex min-w-0 flex-1 overflow-hidden rounded-lg border border-input-border bg-input focus-within:ring-2 focus-within:ring-ring">
                <input
                  type="text"
                  inputMode="email"
                  autoComplete="off"
                  placeholder="e.g. sales"
                  value={aliasInput}
                  onChange={(e) => setAliasInput(e.target.value)}
                  disabled={!groupActive}
                  className="min-w-0 flex-1 bg-transparent px-3 py-2 text-sm text-foreground focus:outline-none disabled:opacity-50"
                />
                <span className="shrink-0 border-l border-input-border bg-secondary px-3 py-2 text-sm text-muted-foreground">
                  @{groupDomain}
                </span>
              </div>
              <button
                type="submit"
                disabled={aliasSaving || !aliasInput.trim() || !groupActive}
                className="min-h-[42px] shrink-0 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50"
              >
                {aliasSaving ? "Adding…" : "Add"}
              </button>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs uppercase tracking-wide text-label">
              Display name (optional)
            </label>
            <input
              type="text"
              value={newAliasDisplayName}
              onChange={(e) => setNewAliasDisplayName(e.target.value)}
              placeholder="How the team name appears when sending from this alias"
              disabled={!groupActive}
              className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
            />
          </div>
          {aliasError && <p className="text-xs text-red-500">{aliasError}</p>}
        </form>
        <div className="border-t border-border pt-3">
          <p className="mb-2 text-xs font-medium uppercase tracking-wide text-label">
            Current aliases
          </p>
          {aliasLoading ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : groupAliases && groupAliases.length === 0 ? (
            <p className="text-sm text-muted-foreground">None yet.</p>
          ) : (
            <ul className="max-h-48 space-y-2 overflow-y-auto">
              {(groupAliases ?? []).map((a) => {
                const { local, atDomain } = splitAliasEmailForDisplay(a.email);
                return (
                  <li
                    key={a.id}
                    className="flex flex-col gap-2 rounded-lg border border-border bg-secondary/30 px-3 py-2 sm:flex-row sm:items-center sm:justify-between sm:gap-2"
                  >
                    <div className="min-w-0 shrink-0">
                      <span className="truncate text-sm" title={a.email}>
                        <span className="font-medium text-foreground">
                          {local}
                        </span>
                        {atDomain ? (
                          <span className="text-muted-foreground">
                            {atDomain}
                          </span>
                        ) : null}
                      </span>
                    </div>
                    <GroupAliasDisplayNameInput
                      groupId={groupId}
                      alias={a}
                      useAdminApi={useAdminApi}
                      onSaved={(row) =>
                        setGroupAliases((prev) =>
                          [
                            ...(prev ?? []).map((x) =>
                              x.id === row.id ? row : x,
                            ),
                          ].sort((x, y) => x.email.localeCompare(y.email)),
                        )
                      }
                    />
                    <button
                      type="button"
                      disabled={!groupActive}
                      onClick={() => void onRemoveGroupAlias(a)}
                      className="shrink-0 text-xs text-red-500 hover:text-red-600 underline disabled:opacity-40 disabled:no-underline"
                    >
                      Remove
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        <div className="flex justify-end pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-4 py-2 text-sm text-foreground hover:bg-secondary"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
