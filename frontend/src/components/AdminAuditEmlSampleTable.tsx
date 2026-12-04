import type { BackfillEmlEntry } from "../services/api";

function formatStoredAt(ms: number | null | undefined): string {
  if (ms == null) return "—";
  try {
    return new Date(ms).toLocaleString();
  } catch {
    return String(ms);
  }
}

export type AdminAuditEmlSampleTableProps = {
  sample: BackfillEmlEntry[];
  emlTotal?: number;
  emlEntriesCapped?: boolean;
  onDownloadFull?: () => void;
  downloading?: boolean;
};

export default function AdminAuditEmlSampleTable({
  sample,
  emlTotal = sample.length,
  emlEntriesCapped,
  onDownloadFull,
  downloading = false,
}: AdminAuditEmlSampleTableProps) {
  if (sample.length === 0) return null;

  const showDownload = emlTotal > 20 && onDownloadFull;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[10px] text-muted-foreground">
          {emlTotal > sample.length
            ? `Showing ${sample.length} of ${emlTotal} EML keys`
            : `${emlTotal} EML key${emlTotal === 1 ? "" : "s"}`}
          {emlEntriesCapped ? " (stored entries capped)" : ""}
        </p>
        {showDownload && (
          <button
            type="button"
            disabled={downloading}
            onClick={(e) => {
              e.stopPropagation();
              onDownloadFull();
            }}
            className="rounded-md border border-border px-2 py-0.5 text-[10px] font-medium hover:bg-secondary/50 disabled:opacity-50"
          >
            {downloading ? "Downloading…" : "Download full record"}
          </button>
        )}
      </div>
      <div className="overflow-x-auto rounded border border-border/60">
        <table className="w-full text-[10px] text-left">
          <thead className="bg-secondary/30 text-muted-foreground">
            <tr>
              <th className="px-2 py-1 font-medium">Object key</th>
              <th className="px-2 py-1 font-medium">Direction</th>
              <th className="px-2 py-1 font-medium">Outcome</th>
              <th className="px-2 py-1 font-medium">Stored at</th>
              <th className="px-2 py-1 font-medium">Message / error</th>
            </tr>
          </thead>
          <tbody>
            {sample.map((row) => (
              <tr key={row.object_key} className="border-t border-border/40">
                <td
                  className="max-w-[12rem] truncate px-2 py-1 font-mono"
                  title={row.object_key}
                >
                  {row.object_key}
                </td>
                <td className="px-2 py-1 whitespace-nowrap">{row.direction}</td>
                <td className="px-2 py-1 whitespace-nowrap">{row.outcome}</td>
                <td className="px-2 py-1 whitespace-nowrap">
                  {formatStoredAt(row.stored_at_ms)}
                </td>
                <td
                  className="max-w-[10rem] truncate px-2 py-1 font-mono"
                  title={row.mail_message_id ?? row.error ?? undefined}
                >
                  {row.mail_message_id ?? row.error ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
