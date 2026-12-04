import { useContext } from "react";
import { ImpersonationContext } from "../store/impersonationContext";

export function useImpersonation() {
  const ctx = useContext(ImpersonationContext);
  if (!ctx) {
    throw new Error(
      "useImpersonation must be used within ImpersonationProvider",
    );
  }
  return ctx;
}
