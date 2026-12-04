import { useLayoutEffect, useState } from "react";
import { ChevronDown } from "lucide-react";
import * as api from "../services/api";
import type { BackfillDirection, BackfillResult } from "../services/api";
import MailboxMaintenanceFilterToolbar, {
  AdminMailboxModalHeader,
} from "./MailboxMaintenanceFilterToolbar";
import AdminAuditEmlSampleTable from "./AdminAuditEmlSampleTable";
import { useUi } from "../contexts/uiContext";
import { useMailboxMaintenanceTargets } from "../hooks/useMailboxMaintenanceTargets";

type RowAction = "dry" | "sync" | "overwrite";

type RowBackfillState = {
  loading: RowAction | null;
};

type ResultPopupState = {
  title: string;
  subtitle?: string;
  result?: BackfillResult;
  error?: string;
};

export type BackfillSyncModalProps = {
  isOpen: boolean;
  onClose: () => void;
  onComplete?: () => void;
};

function actionResultTitle(
  action: RowAction | "bucket-sync" | "bucket-overwrite",
): string {
  switch (action) {
    case "dry":
      return "Dry-run result";
    case "sync":
      return "Sync result";
    case "overwrite":
      return "Overwrite result";
    case "bucket-sync":
      return "Bucket sync result";
    case "bucket-overwrite":
      return "Bucket overwrite result";
  }
}

function formatRowResult(result: BackfillResult): string {
  const parts = [
    `${result.scanned} scanned`,
    result.dry_run
      ? `${result.ingested} would import`
      : `${result.ingested} imported`,
    `${result.skipped} skipped`,
  ];
  const inScanned = result.inbound_scanned ?? 0;
  const outScanned = result.outbound_scanned ?? 0;
  if (inScanned > 0 || outScanned > 0) {
    parts.push(`${inScanned} inbound / ${outScanned} outbound`);
  }
  if ((result.overwritten ?? 0) > 0) {
    parts.push(`${result.overwritten} replaced`);
  }
  if (result.errors > 0) parts.push(`${result.errors} errors`);
  return parts.join(" · ");
}

function rowKeyUser(userId: string): string {
  return `user:${userId}`;
}

function rowKeyGroup(groupId: string): string {
  return `group:${groupId}`;
}

function aliasHint(addresses: string[]): string | null {
  if (addresses.length <= 1) return null;
  const extra = addresses.slice(1);
  if (extra.length === 1) return `+1 alias: ${extra[0]}`;
  return `+${extra.length} aliases`;
}

export default function BackfillSyncModal({
  isOpen,
  onClose,
  onComplete,
}: BackfillSyncModalProps) {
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

  const [rowState, setRowState] = useState<Record<string, RowBackfillState>>(
    {},
  );

  const [globalRunning, setGlobalRunning] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [direction, setDirection] = useState<BackfillDirection>("both");
  const [resultPopup, setResultPopup] = useState<ResultPopupState | null>(null);

  useLayoutEffect(() => {
    if (!isOpen) return;
    setRowState({});
    setResultPopup(null);
    setAdvancedOpen(false);
    setDirection("both");
  }, [isOpen]);

  async function runRow(
    rowId: string,
    action: RowAction,
    opts: { userId?: string; groupId?: string; email: string },
  ) {
    const isDry = action === "dry";
    const overwrite = action === "overwrite";
    if (!isDry) {
      const ok = await confirm({
        title: overwrite ? "Overwrite import" : "Import EML",
        message: overwrite
          ? "Re-import matching .eml files: existing rows for the same object key will be deleted and replaced."
          : "Import missing inbound and mailbox outbound .eml files for this scope?",
        confirmLabel: overwrite ? "Overwrite" : "Sync",
        destructive: overwrite,
      });
      if (!ok) return;
    }

    setRowState((prev) => ({
      ...prev,
      [rowId]: { loading: action },
    }));

    try {
      const result = await api.triggerBackfill({
        userId: opts.userId,
        groupId: opts.groupId,
        since: timeRange.since,
        until: timeRange.until,
        dryRun: isDry,
        overwrite,
        direction,
      });
      setRowState((prev) => ({
        ...prev,
        [rowId]: { loading: null },
      }));
      setResultPopup({
        title: actionResultTitle(action),
        subtitle: opts.email,
        result,
      });
      onComplete?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Backfill failed";
      setRowState((prev) => ({
        ...prev,
        [rowId]: { loading: null },
      }));
      setResultPopup({
        title: actionResultTitle(action),
        subtitle: opts.email,
        error: msg,
      });
    }
  }

  async function runGlobal(overwrite: boolean) {
    const action = overwrite ? "bucket-overwrite" : "bucket-sync";
    const ok = await confirm({
      title: overwrite ? "Overwrite entire bucket" : "Sync entire bucket",
      message: overwrite
        ? "Re-import every .eml in object storage for the whole bucket (inbound + mailbox outbound). This may take a long time."
        : "Scan the entire bucket and import any missing keys (inbound + mailbox outbound). This may take a long time.",
      confirmLabel: overwrite ? "Overwrite all" : "Sync all",
      destructive: overwrite,
    });
    if (!ok) return;
    setGlobalRunning(true);
    try {
      const result = await api.triggerBackfill({
        since: timeRange.since,
        until: timeRange.until,
        overwrite,
        direction,
      });
      setResultPopup({
        title: actionResultTitle(action),
        subtitle: "Entire inbound bucket",
        result,
      });
      onComplete?.();
    } catch (err) {
      setResultPopup({
        title: actionResultTitle(action),
        subtitle: "Entire inbound bucket",
        error: err instanceof Error ? err.message : "Backfill failed",
      });
    } finally {
      setGlobalRunning(false);
    }
  }

  function renderActions(
    rowId: string,
    opts: { userId?: string; groupId?: string; email: string },
  ) {
    const st = rowState[rowId];
    const busy = st?.loading;
    const btn =
      "rounded-md px-2 py-1 text-xs font-medium disabled:opacity-50 border border-border hover:bg-secondary/80";
    return (
      <div className="flex flex-wrap gap-1 justify-end">
        <button
          type="button"
          className={btn}
          disabled={!!busy}
          onClick={() => void runRow(rowId, "dry", opts)}
        >
          {busy === "dry" ? "…" : "Dry-run"}
        </button>
        <button
          type="button"
          className={btn}
          disabled={!!busy}
          onClick={() => void runRow(rowId, "sync", opts)}
        >
          {busy === "sync" ? "…" : "Sync"}
        </button>
        <button
          type="button"
          className={`${btn} border-warning-border text-warning-fg`}
          disabled={!!busy}
          onClick={() => void runRow(rowId, "overwrite", opts)}
        >
          {busy === "overwrite" ? "…" : "Overwrite"}
        </button>
      </div>
    );
  }

  function renderResultPopup() {
    if (!resultPopup) return null;
    const { title, subtitle, result, error } = resultPopup;
    return (
      <div
        className="fixed inset-0 z-[60] flex items-center justify-center bg-overlay p-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby="backfill-result-title"
        onClick={() => setResultPopup(null)}
      >
        <div
          className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl sm:max-w-2xl"
          onClick={(e) => e.stopPropagation()}
        >
          <h3
            id="backfill-result-title"
            className="text-base font-semibold text-foreground"
          >
            {title}
          </h3>
          {subtitle && (
            <p className="mt-1 truncate font-mono text-xs text-muted-foreground">
              {subtitle}
            </p>
          )}
          {error ? (
            <p className="mt-4 text-sm text-red-500">{error}</p>
          ) : result ? (
            <div className="mt-4 space-y-2 text-sm text-foreground">
              <p className="text-muted-foreground">{formatRowResult(result)}</p>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                <div>
                  <dt className="text-muted-foreground">Scanned</dt>
                  <dd className="font-medium">{result.scanned}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">
                    {result.dry_run ? "Would import" : "Imported"}
                  </dt>
                  <dd className="font-medium">{result.ingested}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">Skipped</dt>
                  <dd className="font-medium">{result.skipped}</dd>
                </div>
                {(result.overwritten ?? 0) > 0 && (
                  <div>
                    <dt className="text-muted-foreground">Replaced</dt>
                    <dd className="font-medium">{result.overwritten}</dd>
                  </div>
                )}
                {(result.inbound_scanned ?? 0) > 0 ||
                (result.outbound_scanned ?? 0) > 0 ? (
                  <>
                    <div>
                      <dt className="text-muted-foreground">Inbound scanned</dt>
                      <dd className="font-medium">
                        {result.inbound_scanned ?? 0}
                        {result.dry_run
                          ? ` / ${result.inbound_ingested ?? 0} would import`
                          : ` / ${result.inbound_ingested ?? 0} imported`}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground">
                        Outbound scanned
                      </dt>
                      <dd className="font-medium">
                        {result.outbound_scanned ?? 0}
                        {result.dry_run
                          ? ` / ${result.outbound_ingested ?? 0} would import`
                          : ` / ${result.outbound_ingested ?? 0} imported`}
                      </dd>
                    </div>
                  </>
                ) : null}
                {result.errors > 0 && (
                  <div>
                    <dt className="text-muted-foreground">Errors</dt>
                    <dd className="font-medium text-red-500">
                      {result.errors}
                    </dd>
                  </div>
                )}
              </dl>
              {(result.sample?.length ?? 0) > 0 && (
                <AdminAuditEmlSampleTable
                  sample={result.sample ?? []}
                  emlTotal={result.eml_total ?? result.sample?.length ?? 0}
                  emlEntriesCapped={result.eml_entries_capped}
                />
              )}
            </div>
          ) : null}
          <div className="mt-5 flex justify-end">
            <button
              type="button"
              onClick={() => setResultPopup(null)}
              className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-secondary/50"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!isOpen) return null;

  return (
    <>
      {renderResultPopup()}
      <div
        className="fixed inset-0 z-50 flex items-end justify-center bg-overlay p-0 sm:items-center sm:p-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby="backfill-sync-title"
        onClick={onClose}
      >
        <div
          className="flex max-h-[min(92dvh,900px)] w-full max-w-4xl flex-col overflow-hidden rounded-t-xl border border-border bg-card shadow-xl sm:max-h-[90vh] sm:rounded-xl"
          onClick={(e) => e.stopPropagation()}
        >
          <AdminMailboxModalHeader
            titleId="backfill-sync-title"
            title="EML data sync"
            description="Re-ingest inbound and mailbox outbound .eml from object storage (R2 or Azure Blob). Forwarding is skipped for backfilled messages."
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
            <div className="border-t border-border/60 pt-3">
              <label className="flex flex-col gap-1.5 text-xs">
                <span className="font-medium text-muted-foreground">
                  Direction
                </span>
                <select
                  value={direction}
                  onChange={(e) =>
                    setDirection(e.target.value as BackfillDirection)
                  }
                  className="h-8 rounded-md border border-border bg-background px-2 text-sm text-foreground"
                >
                  <option value="both">Inbound + outbound</option>
                  <option value="inbound">Inbound only</option>
                  <option value="outbound">Outbound only</option>
                </select>
              </label>
            </div>
            <div className="border-t border-border/60 pt-3">
              <button
                type="button"
                onClick={() => setAdvancedOpen((open) => !open)}
                aria-expanded={advancedOpen}
                className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
              >
                <ChevronDown
                  className={`h-3.5 w-3.5 shrink-0 transition-transform ${advancedOpen ? "" : "-rotate-90"}`}
                  aria-hidden
                />
                Advanced: entire bucket
              </button>
              {advancedOpen && (
                <div className="mt-2 space-y-2">
                  <p className="text-xs text-muted-foreground">
                    <strong className="text-foreground">Sync</strong> imports
                    missing keys only.{" "}
                    <strong className="text-foreground">Overwrite</strong>{" "}
                    replaces existing rows for the same object key.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={globalRunning}
                      onClick={() => void runGlobal(false)}
                      className="rounded-lg bg-secondary px-3 py-2 text-xs font-semibold text-secondary-foreground hover:opacity-90 disabled:opacity-50"
                    >
                      {globalRunning
                        ? "Working…"
                        : "Advanced: sync entire bucket"}
                    </button>
                    <button
                      type="button"
                      disabled={globalRunning}
                      onClick={() => void runGlobal(true)}
                      className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs font-semibold text-warning-fg hover:opacity-90 disabled:opacity-50"
                    >
                      Advanced: overwrite entire bucket
                    </button>
                  </div>
                </div>
              )}
            </div>
          </MailboxMaintenanceFilterToolbar>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 sm:px-6">
            {loading ? (
              <div className="flex flex-col items-center justify-center gap-2 py-12">
                <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
                <p className="text-sm text-muted-foreground">Loading…</p>
              </div>
            ) : loadError ? (
              <p className="text-sm text-red-500">{loadError}</p>
            ) : tab === "users" ? (
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-2 font-medium">Email</th>
                    <th className="hidden py-2 pr-2 font-medium sm:table-cell">
                      Domain
                    </th>
                    <th className="hidden py-2 pr-2 font-medium md:table-cell">
                      Name
                    </th>
                    <th className="py-2 pr-2 font-medium">Status</th>
                    <th className="py-2 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredUsers.map((u) => {
                    const rowId = rowKeyUser(u.id);
                    const aliases = aliasHint(u.mailbox_addresses);
                    return (
                      <tr
                        key={u.id}
                        className={`border-b border-border/60 ${!u.is_active ? "opacity-50" : ""}`}
                      >
                        <td className="max-w-[10rem] py-2 pr-2 font-mono text-xs">
                          <div className="truncate" title={u.email}>
                            {u.email}
                          </div>
                          {aliases && (
                            <div
                              className="truncate text-[10px] text-muted-foreground"
                              title={u.mailbox_addresses.join(", ")}
                            >
                              {aliases}
                            </div>
                          )}
                        </td>
                        <td className="hidden py-2 pr-2 text-xs sm:table-cell">
                          @{u.domain}
                        </td>
                        <td className="hidden max-w-[8rem] truncate py-2 pr-2 md:table-cell">
                          {u.name || "—"}
                        </td>
                        <td className="py-2 pr-2 text-xs">
                          {u.is_active ? "active" : "inactive"}
                        </td>
                        <td className="py-2">
                          {renderActions(rowId, {
                            userId: u.id,
                            email: u.email,
                          })}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : (
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-2 font-medium">Email</th>
                    <th className="hidden py-2 pr-2 font-medium sm:table-cell">
                      Domain
                    </th>
                    <th className="hidden py-2 pr-2 font-medium md:table-cell">
                      Name
                    </th>
                    <th className="py-2 pr-2 font-medium">Status</th>
                    <th className="py-2 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredGroups.map((g) => {
                    const rowId = rowKeyGroup(g.id);
                    const aliases = aliasHint(g.mailbox_addresses);
                    return (
                      <tr
                        key={g.id}
                        className={`border-b border-border/60 ${!g.is_active ? "opacity-50" : ""}`}
                      >
                        <td className="max-w-[10rem] py-2 pr-2 font-mono text-xs">
                          <div className="truncate" title={g.email}>
                            {g.email}
                          </div>
                          {aliases && (
                            <div
                              className="truncate text-[10px] text-muted-foreground"
                              title={g.mailbox_addresses.join(", ")}
                            >
                              {aliases}
                            </div>
                          )}
                        </td>
                        <td className="hidden py-2 pr-2 text-xs sm:table-cell">
                          @{g.domain}
                        </td>
                        <td className="hidden max-w-[8rem] truncate py-2 pr-2 md:table-cell">
                          {g.name}
                        </td>
                        <td className="py-2 pr-2 text-xs">
                          {g.is_active ? "active" : "inactive"}
                        </td>
                        <td className="py-2">
                          {renderActions(rowId, {
                            groupId: g.id,
                            email: g.email,
                          })}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>

          <div className="shrink-0 border-t border-border px-4 py-3 sm:px-6 flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-border px-3 py-2 text-xs font-medium hover:bg-secondary/50"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </>
  );
}
