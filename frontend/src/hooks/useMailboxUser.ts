import { useAuth } from "./useAuth";
import { useImpersonation } from "./useImpersonation";
import type { UserOut } from "../types";

/**
 * Whose mail/groups are active in the UI: grantor when impersonating, else the logged-in user.
 */
export function useMailboxUser(): UserOut | null {
  const { user } = useAuth();
  const { impersonatingUser } = useImpersonation();
  if (impersonatingUser) {
    return {
      id: impersonatingUser.id,
      email: impersonatingUser.email,
      name: impersonatingUser.name,
      role: user?.role ?? "user",
    };
  }
  return user;
}
