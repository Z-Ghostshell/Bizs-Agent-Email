import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
} from "react";
import * as api from "../services/api";
import {
  filterMailboxMaintenanceTargets,
  type DomainFilter,
  type MailboxMaintenanceTab,
} from "../lib/mailboxMaintenanceFilters";
import type { BackfillTargetGroupOut, BackfillTargetUserOut } from "../types";
import {
  localDateInputValue,
  resolveBackfillTimeRange,
  type TimePreset,
} from "../utils/backfillTimeRange";

export function useMailboxMaintenanceTargets(isOpen: boolean) {
  const [tab, setTab] = useState<MailboxMaintenanceTab>("users");
  const [search, setSearch] = useState("");
  const [timePreset, setTimePreset] = useState<TimePreset>("7d");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [domainFilter, setDomainFilter] = useState<DomainFilter>("all");
  const [supportedDomains, setSupportedDomains] = useState<string[]>([]);
  const [users, setUsers] = useState<BackfillTargetUserOut[]>([]);
  const [groups, setGroups] = useState<BackfillTargetGroupOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const selectTimePreset = useCallback((preset: TimePreset) => {
    if (preset === "custom") {
      const today = localDateInputValue();
      setCustomFrom(today);
      setCustomTo(today);
    }
    setTimePreset(preset);
  }, []);

  const timeRange = useMemo(
    () => resolveBackfillTimeRange(timePreset, customFrom, customTo),
    [timePreset, customFrom, customTo],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const targets = await api.fetchBackfillTargets();
      setSupportedDomains(targets.supported_domains);
      setUsers(targets.users);
      setGroups(targets.groups);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, []);

  useLayoutEffect(() => {
    if (!isOpen) return;
    setTab("users");
    setSearch("");
    setDomainFilter("all");
    setTimePreset("7d");
    setCustomFrom("");
    setCustomTo("");
    setLoadError(null);
    setUsers([]);
    setGroups([]);
    setSupportedDomains([]);
    setLoading(true);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    void load();
  }, [isOpen, load]);

  const filteredUsers = useMemo(
    () => filterMailboxMaintenanceTargets(users, search, domainFilter),
    [users, search, domainFilter],
  );

  const filteredGroups = useMemo(
    () => filterMailboxMaintenanceTargets(groups, search, domainFilter),
    [groups, search, domainFilter],
  );

  return {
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
  };
}
