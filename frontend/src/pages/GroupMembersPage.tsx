import { Navigate, useParams } from "react-router-dom";

/** Legacy URL: opens the members modal on the group inbox via query. */
export default function GroupMembersPage() {
  const { groupId } = useParams<{ groupId: string }>();
  if (!groupId) {
    return <p className="p-6 text-muted-foreground">Invalid group</p>;
  }
  return <Navigate to={`/groups/${groupId}?members=1`} replace />;
}
