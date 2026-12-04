import { useContext } from "react";
import { GroupsContext } from "../contexts/groupsContext";

export function useGroups() {
  const ctx = useContext(GroupsContext);
  if (!ctx) throw new Error("useGroups must be used within GroupsProvider");
  return ctx;
}
