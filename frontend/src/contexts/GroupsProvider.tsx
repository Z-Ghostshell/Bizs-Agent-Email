import { useCallback, useEffect, useMemo, useState } from "react";
import { useImpersonation } from "../hooks/useImpersonation";
import * as api from "../services/api";
import type { GroupOut } from "../types";
import { GroupsContext } from "./groupsContext";

export function GroupsProvider({ children }: { children: React.ReactNode }) {
  const { impersonationKey } = useImpersonation();
  const [groups, setGroups] = useState<GroupOut[]>([]);

  const refreshGroups = useCallback(async () => {
    try {
      const g = await api.fetchGroups();
      setGroups(g);
    } catch {
      // ignore — sidebar stays empty or stale
    }
  }, []);

  useEffect(() => {
    void refreshGroups();
  }, [refreshGroups, impersonationKey]);

  const value = useMemo(
    () => ({ groups, refreshGroups }),
    [groups, refreshGroups],
  );

  return (
    <GroupsContext.Provider value={value}>{children}</GroupsContext.Provider>
  );
}
