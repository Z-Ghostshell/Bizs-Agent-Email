import { Fragment, useCallback, useEffect, useState } from "react";
import * as api from "../services/api";
import type {
  AdminOperationAuditItem,
  BackfillEmlEntry,
  BlobPurgeSample,
} from "../services/api";
import AdminAuditBlobPurgeSampleTable from "./AdminAuditBlobPurgeSampleTable";
import AdminAuditEmlSampleTable from "./AdminAuditEmlSampleTable";

const OPERATION_LABELS: Record<string, string> = {
  r2_backfill: "EML data sync",
  personal_mail_orphans: "Orphan prune",
  deleted_mail_blob_purge: "Blob purge",
};

function formatScope(params: Record<string, unknown>): string {
  const parts: string[] = [];
  if (params.dry_run) parts.push("dry-run");
  if (params.user_id) parts.push(`user ${params.user_id}`);
  if (params.group_id) parts.push(`group ${params.group_id}`);
  if (params.overwrite) parts.push("overwrite");
  if (params.since || params.until) parts.push("time filter");
  return parts.length > 0 ? parts.join(" · ") : "all";
}

function formatSummary(item: AdminOperationAuditItem): string {
  const r = item.result;
  if (!r) return item.error_detail ?? "—";
  if (item.operation === "r2_backfill") {
    return `${r.scanned ?? 0} scanned · ${r.ingested ?? 0} ${r.dry_run ? "would import" : "imported"}`;
  }
  if (item.operation === "personal_mail_orphans") {
    if (r.dry_run) {
      return `would delete ${r.would_delete_threads ?? 0} threads`;
    }
    return `deleted ${r.deleted_threads ?? 0} threads`;
  }
  if (item.operation === "deleted_mail_blob_purge") {
    if (r.dry_run) {
      return `${r.matched ?? 0} matched · ${r.with_blob ?? 0} with blob`;
    }
    return `purged ${r.purged_keys ?? 0} keys · ${r.purged_rows ?? 0} rows · ${r.errors ?? 0} errors`;
  }
  return JSON.stringify(r);
}

function formatWhen(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export type AdminAuditLogTableProps = {
  refreshKey?: number;
};

export default function AdminAuditLogTable({
  refreshKey = 0,
}: AdminAuditLogTableProps) {
  const [items, setItems] = useState<AdminOperationAuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [operation, setOperation] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const limit = 50;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.fetchAdminOperationAudits({
        operation: operation || undefined,
        limit,
        offset,
      });
      setItems(data.items);
      setTotal(data.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load audit log");
    } finally {
      setLoading(false);
    }
  }, [operation, offset]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  async function handleDownloadResult(auditId: string) {
    setDownloadingId(auditId);
    try {
      await api.downloadAdminOperationAuditResult(auditId);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Download failed");
    } finally {
      setDownloadingId(null);
    }
  }

  function renderExpandedDetails(item: AdminOperationAuditItem) {
    const r = item.result;
    const backfillSample =
      item.operation === "r2_backfill" && r && Array.isArray(r.sample)
        ? (r.sample as BackfillEmlEntry[])
        : null;
    const purgeSample =
      item.operation === "deleted_mail_blob_purge" &&
      r &&
      Array.isArray(r.sample)
        ? (r.sample as BlobPurgeSample[])
        : null;

    return (
      <div className="space-y-3" onClick={(e) => e.stopPropagation()}>
        {backfillSample && backfillSample.length > 0 && (
          <AdminAuditEmlSampleTable
            sample={backfillSample}
            emlTotal={
              typeof r?.eml_total === "number"
                ? r.eml_total
                : backfillSample.length
            }
            emlEntriesCapped={Boolean(r?.eml_entries_capped)}
            onDownloadFull={
              typeof r?.eml_total === "number" && r.eml_total > 20
                ? () => void handleDownloadResult(item.id)
                : undefined
            }
            downloading={downloadingId === item.id}
          />
        )}
        {purgeSample && purgeSample.length > 0 && (
          <AdminAuditBlobPurgeSampleTable sample={purgeSample} />
        )}
        <pre className="text-[10px] overflow-x-auto whitespace-pre-wrap break-all text-foreground">
          {JSON.stringify(
            {
              request_params: item.request_params,
              result: item.result,
              error_detail: item.error_detail,
              duration_ms: item.duration_ms,
            },
            null,
            2,
          )}
        </pre>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label
          className="text-xs text-muted-foreground"
          htmlFor="audit-op-filter"
        >
          Operation
        </label>
        <select
          id="audit-op-filter"
          value={operation}
          onChange={(e) => {
            setOperation(e.target.value);
            setOffset(0);
          }}
          className="rounded-md border border-input-border bg-input px-2 py-1 text-xs text-foreground"
        >
          <option value="">All</option>
          <option value="r2_backfill">EML data sync</option>
          <option value="personal_mail_orphans">Orphan prune</option>
          <option value="deleted_mail_blob_purge">Blob purge</option>
        </select>
        {loading && (
          <span className="text-xs text-muted-foreground">Loading…</span>
        )}
      </div>

      {error && <p className="text-xs text-red-500">{error}</p>}

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-xs text-left">
          <thead className="bg-secondary/40 text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Time</th>
              <th className="px-3 py-2 font-medium">Operator</th>
              <th className="px-3 py-2 font-medium">Operation</th>
              <th className="px-3 py-2 font-medium">Scope</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Summary</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && !loading && (
              <tr>
                <td
                  colSpan={6}
                  className="px-3 py-4 text-center text-muted-foreground"
                >
                  No audit entries yet.
                </td>
              </tr>
            )}
            {items.map((item) => (
              <Fragment key={item.id}>
                <tr
                  className="border-t border-border hover:bg-secondary/20 cursor-pointer"
                  onClick={() =>
                    setExpandedId(expandedId === item.id ? null : item.id)
                  }
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    {formatWhen(item.created_at)}
                  </td>
                  <td className="px-3 py-2">{item.actor_email}</td>
                  <td className="px-3 py-2">
                    {OPERATION_LABELS[item.operation] ?? item.operation}
                  </td>
                  <td className="px-3 py-2">
                    {formatScope(item.request_params)}
                  </td>
                  <td className="px-3 py-2">
                    {item.success ? (
                      <span className="text-green-600">OK</span>
                    ) : (
                      <span className="text-red-500">Failed</span>
                    )}
                  </td>
                  <td className="px-3 py-2 max-w-[14rem] truncate">
                    {formatSummary(item)}
                  </td>
                </tr>
                {expandedId === item.id && (
                  <tr className="border-t border-border bg-input/40">
                    <td colSpan={6} className="px-3 py-2">
                      {renderExpandedDetails(item)}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>
          Showing {items.length} of {total}
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={offset === 0 || loading}
            onClick={() => setOffset(Math.max(0, offset - limit))}
            className="rounded-md border border-border px-2 py-1 disabled:opacity-50"
          >
            Previous
          </button>
          <button
            type="button"
            disabled={offset + limit >= total || loading}
            onClick={() => setOffset(offset + limit)}
            className="rounded-md border border-border px-2 py-1 disabled:opacity-50"
          >
            Next
          </button>
        </div>
      </div>
    </div>
  );
}
