import { createContext } from "react";
import type { GroupOut } from "../types";

export type GroupsCtx = {
  groups: GroupOut[];
  refreshGroups: () => Promise<void>;
};

export const GroupsContext = createContext<GroupsCtx | null>(null);
