import { useCallback, useEffect, useState } from "react";
import { ScrollText } from "lucide-react";
import GroupRulePermissionHint from "../components/GroupRulePermissionHint";
import RuleExecutionLogDetailModal from "../components/RuleExecutionLogDetailModal";
import * as api from "../services/api";
import type { LogOwnerFilter, RuleLogEntry } from "../types";
import { useAuth } from "../hooks/useAuth";
import { useGroups } from "../hooks/useGroups";
import { useImpersonation } from "../hooks/useImpersonation";
import { useUi } from "../contexts/uiContext";
import {
  canManageGroupRules,
  lacksGroupRulePermission,
} from "../lib/groupRulePermissions";

type LogFilterValue = "all" | "personal" | `group:${string}`;

function parseLogFilter(value: LogFilterValue): {
  ownerFilter: LogOwnerFilter;
  groupId?: string;
} {
  if (value === "all") return { ownerFilter: "all" };
  if (value === "personal") return { ownerFilter: "personal" };
  if (value.startsWith("group:")) {
    return { ownerFilter: "group", groupId: value.slice("group:".length) };
  }
  return { ownerFilter: "all" };
}

function logThreadLink(log: RuleLogEntry) {
  if (!log.thread_id) return null;
  if (log.owner_type === "group") {
    return `/groups/${log.owner_id}/${log.thread_id}`;
  }
  return `/mail/${log.thread_id}`;
}

const detailBtnClass =
  "rounded-md border border-border px-2 py-1 text-xs font-medium text-foreground hover:bg-secondary/40";

export default function RuleExecutionLogPage() {
  const { user } = useAuth();
  const { isImpersonating } = useImpersonation();
  const { groups } = useGroups();
  const { toast } = useUi();
  const [logFilter, setLogFilter] = useState<LogFilterValue>("all");
  const [logs, setLogs] = useState<RuleLogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [detailLog, setDetailLog] = useState<RuleLogEntry | null>(null);
  const showReplay = user?.role === "admin" && !isImpersonating;
  const hasGroups = groups.length > 0;
  const { ownerFilter, groupId: filterGroupId } = parseLogFilter(logFilter);
  const filteredGroup =
    ownerFilter === "group" && filterGroupId
      ? groups.find((g) => g.id === filterGroupId)
      : undefined;
  const groupLogsDenied =
    ownerFilter === "group" &&
    !!filterGroupId &&
    lacksGroupRulePermission(filteredGroup?.my_role);

  const groupNameById = useCallback(
    (id: string) => groups.find((g) => g.id === id)?.name ?? id,
    [groups],
  );

  function ownerLabel(log: RuleLogEntry) {
    if (log.owner_type === "personal") return "Personal";
    return groupNameById(log.owner_id);
  }

  const loadLogs = useCallback(async () => {
    setLoading(true);
    try {
      if (groupLogsDenied) {
        setLogs([]);
        return;
      }
      const l = await api.fetchRuleLogs({
        ownerFilter,
        groupId: filterGroupId,
        limit: 100,
      });
      setLogs(l);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Failed to load logs", "error");
    } finally {
      setLoading(false);
    }
  }, [ownerFilter, filterGroupId, groupLogsDenied, toast]);

  useEffect(() => {
    if (!hasGroups && logFilter !== "personal") {
      setLogFilter("personal");
    }
  }, [hasGroups, logFilter]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const detailThreadHref = detailLog ? logThreadLink(detailLog) : null;

  return (
    <div className="flex-1 overflow-y-auto overflow-x-hidden p-4 md:p-6 max-w-4xl mx-auto space-y-6 w-full min-w-0">
      <div className="flex items-center gap-2">
        <ScrollText className="h-6 w-6 text-muted-foreground" />
        <h1 className="text-xl font-display text-heading">Execution log</h1>
      </div>

      <p className="text-sm text-muted-foreground">
        {hasGroups
          ? "Rule evaluations across personal and group mailboxes, newest first."
          : "Rule evaluations for your personal mailbox, newest first."}
      </p>

      {hasGroups && (
        <div className="flex flex-wrap gap-3 items-end">
          <label className="text-sm space-y-1 min-w-[14rem]">
            <span className="text-label">Filter</span>
            <select
              className="block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
              value={logFilter}
              onChange={(e) => setLogFilter(e.target.value as LogFilterValue)}
            >
              <option value="all">All (personal + managed groups)</option>
              <option value="personal">Personal only</option>
              {groups.map((g) => (
                <option key={g.id} value={`group:${g.id}`}>
                  Group: {g.name}
                  {!canManageGroupRules(g.my_role) ? " (view only)" : ""}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}

      {groupLogsDenied && filteredGroup && (
        <GroupRulePermissionHint
          groupName={filteredGroup.name}
          role={filteredGroup.my_role}
        />
      )}

      <section className="rounded-xl border border-border bg-card p-6 space-y-4 min-w-0 overflow-hidden">
        {groupLogsDenied ? (
          <p className="text-sm text-muted-foreground">
            Select a group where you are an owner or manager to view execution
            logs.
          </p>
        ) : loading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : logs.length === 0 ? (
          <p className="text-sm text-muted-foreground">No log entries.</p>
        ) : (
          <table className="w-full table-fixed text-sm">
            <colgroup>
              <col className="w-[24%]" />
              <col className="w-[13%]" />
              <col className="w-[20%]" />
              <col className="w-[8%]" />
              <col className="w-[11%]" />
              <col className="w-[7%]" />
              <col className="w-[17%]" />
            </colgroup>
            <thead>
              <tr className="text-left text-label border-b border-border">
                <th className="py-2 pr-2 truncate">Time</th>
                <th className="py-2 pr-2 truncate">Mailbox</th>
                <th className="py-2 pr-2 truncate">Rule</th>
                <th className="py-2 pr-2">Match</th>
                <th className="py-2 pr-2 truncate">Action</th>
                <th className="py-2 pr-2">OK</th>
                <th className="py-2 truncate">Detail</th>
              </tr>
            </thead>
            <tbody>
              {logs.map((log) => {
                const timeLabel = new Date(log.created_at).toLocaleString();
                const mailbox = ownerLabel(log);
                return (
                  <tr key={log.id} className="border-b border-border/60">
                    <td
                      className="py-2 pr-2 text-muted-foreground truncate"
                      title={timeLabel}
                    >
                      {timeLabel}
                    </td>
                    <td className="py-2 pr-2 truncate" title={mailbox}>
                      {mailbox}
                    </td>
                    <td className="py-2 pr-2 truncate" title={log.rule_name}>
                      {log.rule_name}
                    </td>
                    <td className="py-2 pr-2">{log.matched ? "Yes" : "No"}</td>
                    <td
                      className="py-2 pr-2 truncate"
                      title={log.action_executed ?? undefined}
                    >
                      {log.action_executed ?? "—"}
                    </td>
                    <td className="py-2 pr-2">
                      {log.action_success == null
                        ? "—"
                        : log.action_success
                          ? "Yes"
                          : "No"}
                    </td>
                    <td className="py-2">
                      <button
                        type="button"
                        className={detailBtnClass}
                        onClick={() => setDetailLog(log)}
                      >
                        Details
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>

      <RuleExecutionLogDetailModal
        open={detailLog != null}
        log={detailLog}
        mailboxLabel={detailLog ? ownerLabel(detailLog) : ""}
        threadHref={detailThreadHref}
        showReplay={showReplay}
        onClose={() => setDetailLog(null)}
      />
    </div>
  );
}
