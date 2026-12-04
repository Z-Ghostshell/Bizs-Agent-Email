import { useLayoutEffect, useState } from "react";
import * as api from "../services/api";
import type { BlobPurgeResult } from "../services/api";
import MailboxMaintenanceFilterToolbar, {
  AdminMailboxModalHeader,
} from "./MailboxMaintenanceFilterToolbar";
import { useUi } from "../contexts/uiContext";
import { useMailboxMaintenanceTargets } from "../hooks/useMailboxMaintenanceTargets";

type RowAction = "dry" | "purge";

type ResultPopupState = {
  title: string;
  subtitle?: string;
  result?: BlobPurgeResult;
  error?: string;
};

export type DeletedMailPurgeModalProps = {
  isOpen: boolean;
  onClose: () => void;
  onComplete?: () => void;
};

function rowKeyUser(userId: string): string {
  return `user:${userId}`;
}

function rowKeyGroup(groupId: string): string {
  return `group:${groupId}`;
}

function formatPurgeResult(result: BlobPurgeResult): string {
  const dir = result.by_direction;
  const dirPart =
    dir && (dir.inbound || dir.outbound)
      ? ` · ${dir.inbound ?? 0} inbound / ${dir.outbound ?? 0} outbound`
      : "";
  const skipLive =
    (result.skipped_live_reference ?? 0) > 0
      ? ` · ${result.skipped_live_reference} skipped (live DB ref)`
      : "";
  if (result.dry_run) {
    return `${result.matched} matched · ${result.with_blob} with blob · ${result.without_blob} no blob${dirPart}${skipLive}`;
  }
  const noBlobClosed =
    (result.without_blob ?? 0) > 0
      ? ` · ${result.without_blob} no blob closed`
      : "";
  return `${result.purged_keys} keys purged · ${result.purged_rows} rows · ${result.errors} errors${dirPart}${skipLive}${noBlobClosed}`;
}

const actionBtnClass =
  "rounded-md px-2 py-1 text-xs font-medium disabled:opacity-50 border border-border hover:bg-secondary/80";

const purgeBtnClass = `${actionBtnClass} border-warning-border text-warning-fg`;

const dryRunGlobalBtnClass =
  "rounded-lg bg-secondary px-3 py-2 text-xs font-semibold text-secondary-foreground hover:opacity-90 disabled:opacity-50";

const purgeAllBtnClass =
  "rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs font-semibold text-warning-fg hover:opacity-90 disabled:opacity-50";

export default function DeletedMailPurgeModal({
  isOpen,
  onClose,
  onComplete,
}: DeletedMailPurgeModalProps) {
  const { confirm } = useUi();
  const {
    tab,
    setTab,
    search,
    setSearch,
    timePreset,
    selectTimePreset,
    customFrom,
    setCustomFrom,
    customTo,
    setCustomTo,
    domainFilter,
    setDomainFilter,
    supportedDomains,
    filteredUsers,
    filteredGroups,
    loading,
    loadError,
    timeRange,
  } = useMailboxMaintenanceTargets(isOpen);

  const [rowState, setRowState] = useState<Record<string, RowAction | null>>(
    {},
  );
  const [globalRunning, setGlobalRunning] = useState(false);
  const [resultPopup, setResultPopup] = useState<ResultPopupState | null>(null);

  useLayoutEffect(() => {
    if (!isOpen) return;
    setRowState({});
    setResultPopup(null);
  }, [isOpen]);

  async function runRow(
    rowId: string,
    action: RowAction,
    opts: { userId?: string; groupId?: string; email: string },
  ) {
    const isDry = action === "dry";
    if (!isDry) {
      const ok = await confirm({
        title: "Purge blobs",
        message:
          "Permanently delete object-storage .eml files for tombstoned deleted messages in this scope. Tombstones without a stored .eml are marked done (nothing to delete). Database tombstones remain.",
        confirmLabel: "Purge",
        destructive: true,
      });
      if (!ok) return;
    }

    setRowState((prev) => ({ ...prev, [rowId]: action }));
    try {
      const result = await api.purgeDeletedMailBlobs({
        userId: opts.userId,
        groupId: opts.groupId,
        since: timeRange.since,
        until: timeRange.until,
        dryRun: isDry,
      });
      setRowState((prev) => ({ ...prev, [rowId]: null }));
      setResultPopup({
        title: isDry ? "Dry-run result" : "Purge result",
        subtitle: opts.email,
        result,
      });
      onComplete?.();
    } catch (err) {
      setRowState((prev) => ({ ...prev, [rowId]: null }));
      setResultPopup({
        title: isDry ? "Dry-run result" : "Purge result",
        subtitle: opts.email,
        error: err instanceof Error ? err.message : "Purge failed",
      });
    }
  }

  async function runGlobalPurge(dryRun: boolean) {
    if (!dryRun) {
      const ok = await confirm({
        title: "Purge all pending blobs",
        message:
          "Delete all pending object-storage blobs for tombstoned messages (no mailbox scope). Tombstones without a stored .eml are marked done.",
        confirmLabel: "Purge all",
        destructive: true,
      });
      if (!ok) return;
    }
    setGlobalRunning(true);
    try {
      const result = await api.purgeDeletedMailBlobs({
        since: timeRange.since,
        until: timeRange.until,
        dryRun,
      });
      setResultPopup({
        title: dryRun ? "Dry-run (all pending)" : "Purge all result",
        subtitle: "All pending tombstones",
        result,
      });
      onComplete?.();
    } catch (err) {
      setResultPopup({
        title: dryRun ? "Dry-run (all pending)" : "Purge all result",
        error: err instanceof Error ? err.message : "Purge failed",
      });
    } finally {
      setGlobalRunning(false);
    }
  }

  function renderActions(
    rowId: string,
    opts: { userId?: string; groupId?: string; email: string },
  ) {
    const busy = rowState[rowId];
    return (
      <div className="flex flex-wrap gap-1 justify-end">
        <button
          type="button"
          className={actionBtnClass}
          disabled={!!busy}
          onClick={() => void runRow(rowId, "dry", opts)}
        >
          {busy === "dry" ? "…" : "Dry-run"}
        </button>
        <button
          type="button"
          className={purgeBtnClass}
          disabled={!!busy}
          onClick={() => void runRow(rowId, "purge", opts)}
        >
          {busy === "purge" ? "…" : "Purge"}
        </button>
      </div>
    );
  }

  if (!isOpen) return null;

  return (
    <>
      {resultPopup && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-overlay p-4"
          role="dialog"
          aria-modal="true"
          onClick={() => setResultPopup(null)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-base font-semibold text-foreground">
              {resultPopup.title}
            </h3>
            {resultPopup.subtitle && (
              <p className="mt-1 truncate font-mono text-xs text-muted-foreground">
                {resultPopup.subtitle}
              </p>
            )}
            {resultPopup.error ? (
              <p className="mt-4 text-sm text-red-500">{resultPopup.error}</p>
            ) : resultPopup.result ? (
              <p className="mt-4 text-sm text-foreground">
                {formatPurgeResult(resultPopup.result)}
              </p>
            ) : null}
            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={() => setResultPopup(null)}
                className="rounded-lg border border-border px-4 py-2 text-sm"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
      <div
        className="fixed inset-0 z-50 flex items-end justify-center bg-overlay p-0 sm:items-center sm:p-4"
        role="dialog"
        aria-modal="true"
        onClick={onClose}
      >
        <div
          className="flex max-h-[min(92dvh,900px)] w-full max-w-4xl flex-col overflow-hidden rounded-t-xl border border-border bg-card shadow-xl sm:rounded-xl"
          onClick={(e) => e.stopPropagation()}
        >
          <AdminMailboxModalHeader
            title="Deleted mail blob purge"
            description="Remove .eml files from object storage for messages recorded in the deletion tombstone table. Does not restore database rows."
          />

          <MailboxMaintenanceFilterToolbar
            tab={tab}
            onTabChange={setTab}
            search={search}
            onSearchChange={setSearch}
            supportedDomains={supportedDomains}
            domainFilter={domainFilter}
            onDomainFilterChange={setDomainFilter}
            timePreset={timePreset}
            onTimePresetChange={selectTimePreset}
            customFrom={customFrom}
            onCustomFromChange={setCustomFrom}
            customTo={customTo}
            onCustomToChange={setCustomTo}
          >
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={globalRunning}
                className={dryRunGlobalBtnClass}
                onClick={() => void runGlobalPurge(true)}
              >
                Dry-run all pending
              </button>
              <button
                type="button"
                disabled={globalRunning}
                className={purgeAllBtnClass}
                onClick={() => void runGlobalPurge(false)}
              >
                Purge all pending
              </button>
            </div>
          </MailboxMaintenanceFilterToolbar>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 sm:px-6">
            {loadError && (
              <p className="text-sm text-red-500 mb-2">{loadError}</p>
            )}
            {loading ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : tab === "users" ? (
              <ul className="divide-y divide-border">
                {filteredUsers.map((u) => (
                  <li
                    key={u.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-2"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium truncate">{u.email}</p>
                      {u.name && (
                        <p className="text-xs text-muted-foreground">
                          {u.name}
                        </p>
                      )}
                    </div>
                    {renderActions(rowKeyUser(u.id), {
                      userId: u.id,
                      email: u.email,
                    })}
                  </li>
                ))}
              </ul>
            ) : (
              <ul className="divide-y divide-border">
                {filteredGroups.map((g) => (
                  <li
                    key={g.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-2"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium truncate">{g.email}</p>
                      <p className="text-xs text-muted-foreground">{g.name}</p>
                    </div>
                    {renderActions(rowKeyGroup(g.id), {
                      groupId: g.id,
                      email: g.email,
                    })}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="shrink-0 border-t border-border px-4 py-3 sm:px-6 flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-border px-4 py-2 text-sm"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </>
  );
}
