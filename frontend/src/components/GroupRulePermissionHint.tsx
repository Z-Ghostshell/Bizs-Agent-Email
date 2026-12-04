import { ShieldAlert } from "lucide-react";
import { groupRoleLabel } from "../lib/groupRulePermissions";

type Props = {
  groupName: string;
  role?: string | null;
};

export default function GroupRulePermissionHint({ groupName, role }: Props) {
  const roleLabel = groupRoleLabel(role);

  return (
    <div
      className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-4 text-sm text-amber-950 dark:text-amber-100"
      role="status"
    >
      <div className="flex gap-3">
        <ShieldAlert
          className="h-5 w-5 shrink-0 text-amber-700 dark:text-amber-300"
          aria-hidden
        />
        <div className="space-y-1.5">
          <p className="font-medium">
            You can&apos;t manage Smart Rules for {groupName}
          </p>
          <p className="text-amber-900/85 dark:text-amber-100/85">
            Your role in this group is{" "}
            <span className="font-medium">{roleLabel}</span>. Only owners and
            managers can view or edit group rules and execution logs. Ask a
            group owner to promote you to manager if you need access.
          </p>
        </div>
      </div>
    </div>
  );
}
