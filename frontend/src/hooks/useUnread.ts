import { useContext } from "react";
import { UnreadContext } from "../store/unreadContext";

export function useUnread() {
  const ctx = useContext(UnreadContext);
  if (!ctx) {
    throw new Error("useUnread must be used within UnreadProvider");
  }
  return ctx;
}
