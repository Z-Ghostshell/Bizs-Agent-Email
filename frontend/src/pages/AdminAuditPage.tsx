import { useState } from "react";
import { Navigate } from "react-router-dom";
import AdminAuditLogTable from "../components/AdminAuditLogTable";
import AdminSystemOperationLogTable from "../components/AdminSystemOperationLogTable";
import { useAuth } from "../hooks/useAuth";

type AuditTab = "maintenance" | "system";

export default function AdminAuditPage() {
  const { user } = useAuth();
  const [refreshKey, setRefreshKey] = useState(0);
  const [tab, setTab] = useState<AuditTab>("maintenance");

  if (user?.role !== "admin") {
    return <Navigate to="/mail" replace />;
  }

  return (
    <div className="mx-auto flex min-h-0 w-full min-w-0 max-w-5xl flex-1 overflow-y-auto px-4 py-4 sm:p-6">
      <div className="w-full min-w-0 space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="font-display text-xl text-heading sm:text-2xl">
              Admin audit &amp; logs
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Maintenance tool runs and system outbound email activity
              (verification codes and auto-forward).
            </p>
          </div>
          <button
            type="button"
            onClick={() => setRefreshKey((k) => k + 1)}
            className="rounded-lg border border-border bg-secondary px-4 py-2 text-sm font-medium text-secondary-foreground hover:opacity-90"
          >
            Refresh
          </button>
        </div>

        <div className="flex gap-1 border-b border-border">
          <button
            type="button"
            onClick={() => setTab("maintenance")}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              tab === "maintenance"
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Maintenance operations
          </button>
          <button
            type="button"
            onClick={() => setTab("system")}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              tab === "system"
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            System email log
          </button>
        </div>

        <section className="rounded-xl border border-border bg-card p-4 sm:p-6">
          {tab === "maintenance" ? (
            <AdminAuditLogTable refreshKey={refreshKey} />
          ) : (
            <AdminSystemOperationLogTable refreshKey={refreshKey} />
          )}
        </section>
      </div>
    </div>
  );
}
