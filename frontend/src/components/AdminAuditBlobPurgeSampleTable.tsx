import type { BlobPurgeSample } from "../services/api";

export type AdminAuditBlobPurgeSampleTableProps = {
  sample: BlobPurgeSample[];
};

export default function AdminAuditBlobPurgeSampleTable({
  sample,
}: AdminAuditBlobPurgeSampleTableProps) {
  if (sample.length === 0) return null;

  return (
    <div className="space-y-2">
      <p className="text-[10px] text-muted-foreground">
        Sample ({sample.length} row{sample.length === 1 ? "" : "s"})
      </p>
      <div className="overflow-x-auto rounded border border-border/60">
        <table className="w-full text-[10px] text-left">
          <thead className="bg-secondary/30 text-muted-foreground">
            <tr>
              <th className="px-2 py-1 font-medium">Object key</th>
              <th className="px-2 py-1 font-medium">Direction</th>
              <th className="px-2 py-1 font-medium">Mailbox</th>
              <th className="px-2 py-1 font-medium">Subject</th>
            </tr>
          </thead>
          <tbody>
            {sample.map((row) => (
              <tr key={row.id} className="border-t border-border/40">
                <td
                  className="max-w-[12rem] truncate px-2 py-1 font-mono"
                  title={row.r2_object_key ?? undefined}
                >
                  {row.r2_object_key ?? "—"}
                </td>
                <td className="px-2 py-1 whitespace-nowrap">{row.direction}</td>
                <td
                  className="max-w-[8rem] truncate px-2 py-1"
                  title={row.mailbox ?? undefined}
                >
                  {row.mailbox ?? "—"}
                </td>
                <td
                  className="max-w-[10rem] truncate px-2 py-1"
                  title={row.subject ?? undefined}
                >
                  {row.subject ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
