import { useState } from "react";
import { Link, Navigate } from "react-router-dom";
import BackfillSyncModal from "../components/BackfillSyncModal";
import DeletedMailPurgeModal from "../components/DeletedMailPurgeModal";
import * as api from "../services/api";
import type { PersonalMailOrphansResult } from "../services/api";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";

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

export default function AdminMaintenancePage() {
  const { user } = useAuth();
  const { confirm, toast } = useUi();

  const [backfillModalOpen, setBackfillModalOpen] = useState(false);
  const [purgeModalOpen, setPurgeModalOpen] = useState(false);
  const [orphanRunning, setOrphanRunning] = useState(false);
  const [orphanResult, setOrphanResult] =
    useState<PersonalMailOrphansResult | null>(null);
  const [orphanError, setOrphanError] = useState<string | null>(null);

  if (user?.role !== "admin") {
    return <Navigate to="/mail" replace />;
  }

  async function runOrphanPrune(dryRun: boolean) {
    if (!dryRun) {
      const ok = await confirm({
        title: "Delete orphan personal threads",
        message:
          "Permanently delete mail_messages and email_threads for orphan personal rows (see design doc). Run a dry-run first if unsure.",
        confirmLabel: "Delete",
        destructive: true,
      });
      if (!ok) return;
    }
    setOrphanError(null);
    setOrphanResult(null);
    setOrphanRunning(true);
    try {
      const result = await api.prunePersonalMailOrphans({ dryRun });
      setOrphanResult(result);
      toast(
        dryRun
          ? `Dry-run: ${result.would_delete_threads} thread(s), ${result.would_delete_messages} message(s) would be removed`
          : `Deleted ${result.deleted_threads} thread(s), ${result.deleted_messages} message(s)`,
        "success",
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Request failed";
      setOrphanError(msg);
      toast(msg, "error");
    } finally {
      setOrphanRunning(false);
    }
  }

  return (
    <div className="mx-auto flex min-h-0 w-full min-w-0 max-w-4xl flex-1 overflow-y-auto px-4 py-4 sm:p-6">
      <div className="w-full min-w-0 space-y-6">
        <div>
          <h1 className="font-display text-xl text-heading sm:text-2xl">
            Maintenance tools
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            EML data sync, blob purge, and database hygiene for mail storage.
            Each run is recorded in{" "}
            <Link
              to="/admin/audit"
              className="text-link hover:text-link-hover underline"
            >
              Audit &amp; logs
            </Link>
            .
          </p>
        </div>

        <Section title="EML data sync">
          <p className="text-sm text-muted-foreground">
            Scan inbound object storage and re-ingest .eml files per user or
            group, with optional time range.{" "}
            <strong className="text-foreground">Sync</strong> only adds missing
            keys. <strong className="text-foreground">Overwrite</strong> deletes
            and re-imports matching messages for the selected mailbox and time
            range — use this to fix stale bodies, wrong storage keys, or after
            parser upgrades. Forwarding is skipped for backfilled messages.
          </p>
          <button
            type="button"
            onClick={() => setBackfillModalOpen(true)}
            className="rounded-lg bg-secondary text-secondary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90"
          >
            EML data sync…
          </button>
        </Section>

        <Section title="Deleted mail blob purge">
          <p className="text-sm text-muted-foreground">
            Delete object-storage .eml files for messages recorded when
            conversations were removed from the database. This does not restore
            threads; after purge, backfill will not re-import those inbound
            keys.
          </p>
          <button
            type="button"
            onClick={() => setPurgeModalOpen(true)}
            className="rounded-lg bg-secondary text-secondary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90"
          >
            Blob purge…
          </button>
        </Section>

        <Section title="Orphan personal threads">
          <p className="text-sm text-muted-foreground">
            Database-only cleanup: find personal threads whose mailbox is
            missing or whose address is no longer claimed by any user or alias.
            This is separate from{" "}
            <strong className="text-foreground">EML data sync</strong>. Run{" "}
            <strong className="text-foreground">Dry-run</strong> first to review
            counts.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void runOrphanPrune(true)}
              disabled={orphanRunning}
              className="rounded-lg bg-secondary text-secondary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50"
            >
              {orphanRunning ? "Working…" : "Dry-run (scan)"}
            </button>
            <button
              type="button"
              onClick={() => void runOrphanPrune(false)}
              disabled={orphanRunning}
              className="rounded-lg border border-warning-border bg-warning-bg font-semibold px-4 py-2 text-sm text-warning-fg hover:opacity-90 disabled:opacity-50"
            >
              {orphanRunning ? "Working…" : "Delete orphans"}
            </button>
          </div>
          {orphanError && (
            <p className="text-red-500 text-xs mt-1">{orphanError}</p>
          )}
          {orphanResult && (
            <div className="mt-2 rounded-lg border border-input-border bg-input/60 p-3 text-xs text-foreground space-y-1">
              <p>
                <span className="text-muted-foreground">Dry-run:</span>{" "}
                {orphanResult.dry_run ? "yes" : "no"}
              </p>
              {(orphanResult.would_delete_threads > 0 ||
                orphanResult.would_delete_messages > 0) && (
                <>
                  <p>
                    <span className="text-muted-foreground">
                      Would delete threads:
                    </span>{" "}
                    {orphanResult.would_delete_threads}
                  </p>
                  <p>
                    <span className="text-muted-foreground">
                      Would delete messages:
                    </span>{" "}
                    {orphanResult.would_delete_messages}
                  </p>
                </>
              )}
              {(orphanResult.deleted_threads > 0 ||
                orphanResult.deleted_messages > 0) && (
                <>
                  <p>
                    <span className="text-muted-foreground">
                      Deleted threads:
                    </span>{" "}
                    <span className="text-link">
                      {orphanResult.deleted_threads}
                    </span>
                  </p>
                  <p>
                    <span className="text-muted-foreground">
                      Deleted messages:
                    </span>{" "}
                    <span className="text-link">
                      {orphanResult.deleted_messages}
                    </span>
                  </p>
                </>
              )}
              {orphanResult.sample_thread_ids.length > 0 && (
                <p className="break-all">
                  <span className="text-muted-foreground">
                    Sample thread ids:
                  </span>{" "}
                  {orphanResult.sample_thread_ids.join(", ")}
                </p>
              )}
            </div>
          )}
        </Section>
      </div>

      <BackfillSyncModal
        isOpen={backfillModalOpen}
        onClose={() => setBackfillModalOpen(false)}
      />
      <DeletedMailPurgeModal
        isOpen={purgeModalOpen}
        onClose={() => setPurgeModalOpen(false)}
      />
    </div>
  );
}
