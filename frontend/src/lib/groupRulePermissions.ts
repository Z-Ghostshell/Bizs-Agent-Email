/** Roles that may view or manage group Smart Rules and execution logs. */
export const GROUP_RULE_MANAGE_ROLES = new Set(["owner", "manager"]);

export function canManageGroupRules(role?: string | null): boolean {
  if (role == null) return true;
  return GROUP_RULE_MANAGE_ROLES.has(role);
}

/** True when the user's role is known and does not allow rule management. */
export function lacksGroupRulePermission(role?: string | null): boolean {
  if (role == null) return false;
  return !GROUP_RULE_MANAGE_ROLES.has(role);
}

const ROLE_LABELS: Record<string, string> = {
  owner: "owner",
  manager: "manager",
  member: "member",
  viewer: "viewer",
};

export function groupRoleLabel(role?: string | null): string {
  if (!role) return "unknown";
  return ROLE_LABELS[role] ?? role;
}
