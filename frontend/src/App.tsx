import { Navigate, Route, Routes } from "react-router-dom";
import AppLayout from "./components/AppLayout";
import { GroupsProvider } from "./contexts/GroupsProvider";
import { useAuth } from "./hooks/useAuth";
import { useImpersonation } from "./hooks/useImpersonation";
import GroupAdminPage from "./pages/GroupAdminPage";
import AdminAuditPage from "./pages/AdminAuditPage";
import AdminMaintenancePage from "./pages/AdminMaintenancePage";
import GroupMembersPage from "./pages/GroupMembersPage";
import UserAdminPage from "./pages/UserAdminPage";
import GroupThreadPage from "./pages/GroupThreadPage";
import GroupThreadsPage, {
  GroupThreadsPlaceholder,
} from "./pages/GroupThreadsPage";
import DocsPage from "./pages/DocsPage";
import LoginPage from "./pages/LoginPage";
import MailboxPage, { MailInboxPlaceholder } from "./pages/MailboxPage";
import EmailRulesPage from "./pages/EmailRulesPage";
import RuleExecutionLogPage from "./pages/RuleExecutionLogPage";
import SettingsPage from "./pages/SettingsPage";
import ThreadPage from "./pages/ThreadPage";
import { UnreadProvider } from "./store/UnreadProvider";

function ImpersonationBlockRoute({ children }: { children: React.ReactNode }) {
  const { isImpersonating } = useImpersonation();
  if (isImpersonating) {
    return <Navigate to="/mail" replace />;
  }
  return <>{children}</>;
}

function PrivateRoute({ children }: { children: React.ReactNode }) {
  const { user, ready } = useAuth();
  if (!ready) {
    return (
      <div className="min-h-screen flex items-center justify-center text-muted-foreground bg-background">
        Loading…
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  return (
    <GroupsProvider>
      <UnreadProvider>
        <AppLayout>{children}</AppLayout>
      </UnreadProvider>
    </GroupsProvider>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />

      {/* Public API docs — no login required */}
      <Route path="/docs" element={<DocsPage />} />

      {/* Personal mail — master / detail */}
      <Route
        path="/mail"
        element={
          <PrivateRoute>
            <MailboxPage />
          </PrivateRoute>
        }
      >
        <Route index element={<MailInboxPlaceholder />} />
        <Route path=":threadId" element={<ThreadPage />} />
      </Route>

      {/* Admin */}
      <Route
        path="/admin/users"
        element={
          <PrivateRoute>
            <ImpersonationBlockRoute>
              <UserAdminPage />
            </ImpersonationBlockRoute>
          </PrivateRoute>
        }
      />
      <Route
        path="/admin/audit"
        element={
          <PrivateRoute>
            <ImpersonationBlockRoute>
              <AdminAuditPage />
            </ImpersonationBlockRoute>
          </PrivateRoute>
        }
      />
      <Route
        path="/admin/operation-audit"
        element={<Navigate to="/admin/audit" replace />}
      />
      <Route
        path="/admin/maintenance"
        element={
          <PrivateRoute>
            <ImpersonationBlockRoute>
              <AdminMaintenancePage />
            </ImpersonationBlockRoute>
          </PrivateRoute>
        }
      />

      {/* Groups — static paths before :groupId */}
      <Route
        path="/groups/manage"
        element={
          <PrivateRoute>
            <ImpersonationBlockRoute>
              <GroupAdminPage />
            </ImpersonationBlockRoute>
          </PrivateRoute>
        }
      />
      <Route
        path="/groups/:groupId/members"
        element={
          <PrivateRoute>
            <GroupMembersPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/groups/:groupId"
        element={
          <PrivateRoute>
            <GroupThreadsPage />
          </PrivateRoute>
        }
      >
        <Route index element={<GroupThreadsPlaceholder />} />
        <Route path=":threadId" element={<GroupThreadPage />} />
      </Route>

      <Route
        path="/email-rules"
        element={
          <PrivateRoute>
            <EmailRulesPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/email-rules/execution-log"
        element={
          <PrivateRoute>
            <RuleExecutionLogPage />
          </PrivateRoute>
        }
      />

      {/* Settings */}
      <Route
        path="/settings"
        element={
          <PrivateRoute>
            <SettingsPage />
          </PrivateRoute>
        }
      />

      <Route path="/" element={<Navigate to="/mail" replace />} />
    </Routes>
  );
}
