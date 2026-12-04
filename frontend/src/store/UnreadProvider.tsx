import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useImpersonation } from "../hooks/useImpersonation";
import * as api from "../services/api";
import { emitThreadsRefresh, UnreadContext } from "./unreadContext";

const POLL_MS = 30_000;

function countsSnapshot(
  inboxTotal: number,
  byMailbox: Record<string, number>,
  groupUnreadById: Record<string, number>,
): string {
  const mailboxes = Object.keys(byMailbox)
    .sort()
    .map((k) => `${k}:${byMailbox[k]}`)
    .join(",");
  const groups = Object.keys(groupUnreadById)
    .sort()
    .map((k) => `${k}:${groupUnreadById[k]}`)
    .join(",");
  return `${inboxTotal}|${mailboxes}|${groups}`;
}

export function UnreadProvider({ children }: { children: React.ReactNode }) {
  const { impersonationKey, refreshTargets } = useImpersonation();
  const [inboxTotal, setInboxTotal] = useState(0);
  const [byMailbox, setByMailbox] = useState<Record<string, number>>({});
  const [groupUnreadById, setGroupUnreadById] = useState<
    Record<string, number>
  >({});
  const baselineRef = useRef<string | null>(null);

  const refreshUnread = useCallback(async () => {
    if (!api.getToken()) {
      setInboxTotal(0);
      setByMailbox({});
      setGroupUnreadById({});
      baselineRef.current = null;
      return;
    }
    try {
      const [counts] = await Promise.all([
        api.fetchUnreadCounts(),
        refreshTargets(),
      ]);
      const mailbox: Record<string, number> = {};
      for (const row of counts.by_mailbox) {
        mailbox[row.address] = row.count;
      }
      const groups: Record<string, number> = {};
      for (const row of counts.groups) {
        groups[row.group_id] = row.unread_count;
      }
      const snapshot = countsSnapshot(counts.inbox_total, mailbox, groups);
      const baseline = baselineRef.current;
      setInboxTotal(counts.inbox_total);
      setByMailbox(mailbox);
      setGroupUnreadById(groups);
      if (baseline !== null && baseline !== snapshot) {
        emitThreadsRefresh();
      }
      baselineRef.current = snapshot;
    } catch {
      // keep last known counts
    }
  }, [refreshTargets]);

  useEffect(() => {
    baselineRef.current = null;
    void refreshUnread();
  }, [refreshUnread, impersonationKey]);

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "visible") void refreshUnread();
    };
    const onFocus = () => {
      void refreshUnread();
    };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("focus", onFocus);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refreshUnread();
    }, POLL_MS);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("focus", onFocus);
      window.clearInterval(timer);
    };
  }, [refreshUnread]);

  const value = useMemo(
    () => ({
      inboxTotal,
      byMailbox,
      groupUnreadById,
      refreshUnread,
    }),
    [inboxTotal, byMailbox, groupUnreadById, refreshUnread],
  );

  return (
    <UnreadContext.Provider value={value}>{children}</UnreadContext.Provider>
  );
}
