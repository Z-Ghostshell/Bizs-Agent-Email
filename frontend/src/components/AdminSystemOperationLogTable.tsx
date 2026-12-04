import { Fragment, useCallback, useEffect, useState } from "react";
import * as api from "../services/api";
import type { SystemOutboundOperationLogItem } from "../services/api";

const OPERATION_LABELS: Record<string, string> = {
  verification: "Verification",
  auto_forward: "Auto-forward",
};

const TRIGGER_LABELS: Record<string, string> = {
  set_forwarding: "Set forwarding",
  resend_verification: "Resend code",
  inbound_personal: "Inbound personal",
  inbound_group_member: "Inbound group member",
};

function formatWhen(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function formatAccount(item: SystemOutboundOperationLogItem): string {
  if (item.group_email) {
    return `${item.user_email} (${item.group_email})`;
  }
  return item.user_email;
}

export type AdminSystemOperationLogTableProps = {
  refreshKey?: number;
};

export default function AdminSystemOperationLogTable({
  refreshKey = 0,
}: AdminSystemOperationLogTableProps) {
  const [items, setItems] = useState<SystemOutboundOperationLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [operation, setOperation] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const limit = 50;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.fetchAdminSystemOperationLogs({
        operation: operation || undefined,
        limit,
        offset,
      });
      setItems(data.items);
      setTotal(data.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load system logs");
    } finally {
      setLoading(false);
    }
  }, [operation, offset]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label
          className="text-xs text-muted-foreground"
          htmlFor="system-op-filter"
        >
          Operation
        </label>
        <select
          id="system-op-filter"
          value={operation}
          onChange={(e) => {
            setOperation(e.target.value);
            setOffset(0);
          }}
          className="rounded-md border border-input-border bg-input px-2 py-1 text-xs text-foreground"
        >
          <option value="">All</option>
          <option value="verification">Verification</option>
          <option value="auto_forward">Auto-forward</option>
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
              <th className="px-3 py-2 font-medium">Account</th>
              <th className="px-3 py-2 font-medium">Operation</th>
              <th className="px-3 py-2 font-medium">Trigger</th>
              <th className="px-3 py-2 font-medium">Destination</th>
              <th className="px-3 py-2 font-medium">Send</th>
              <th className="px-3 py-2 font-medium">EML</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && !loading && (
              <tr>
                <td
                  colSpan={7}
                  className="px-3 py-4 text-center text-muted-foreground"
                >
                  No system operation entries yet.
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
                  <td className="px-3 py-2 max-w-[10rem] truncate">
                    {formatAccount(item)}
                  </td>
                  <td className="px-3 py-2">
                    {OPERATION_LABELS[item.operation] ?? item.operation}
                  </td>
                  <td className="px-3 py-2">
                    {TRIGGER_LABELS[item.trigger] ?? item.trigger}
                  </td>
                  <td className="px-3 py-2 max-w-[10rem] truncate">
                    {item.destination_email}
                  </td>
                  <td className="px-3 py-2">
                    {item.send_success ? (
                      <span className="text-green-600">OK</span>
                    ) : (
                      <span className="text-red-500">Failed</span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {item.storage_success ? (
                      <span className="text-green-600">OK</span>
                    ) : (
                      <span className="text-amber-600">missing</span>
                    )}
                  </td>
                </tr>
                {expandedId === item.id && (
                  <tr className="border-t border-border bg-input/40">
                    <td colSpan={7} className="px-3 py-2">
                      <pre className="text-[10px] overflow-x-auto whitespace-pre-wrap break-all text-foreground">
                        {JSON.stringify(
                          {
                            inbound_message_id: item.inbound_message_id,
                            subject: item.subject,
                            r2_object_key: item.r2_object_key,
                            r2_bucket: item.r2_bucket,
                            resend_id: item.resend_id,
                            message_id: item.message_id,
                            error_detail: item.error_detail,
                          },
                          null,
                          2,
                        )}
                      </pre>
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
