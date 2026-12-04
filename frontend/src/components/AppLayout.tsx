import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { PenLine, ScrollText, Wrench, Zap } from "lucide-react";
import AccountMenu from "./AccountMenu";
import ComposeMailModal from "./ComposeMailModal";
import ImpersonateControls from "./ImpersonateControls";
import UnreadBadge from "./UnreadBadge";
import { useGroups } from "../hooks/useGroups";
import { useAuth } from "../hooks/useAuth";
import { useImpersonation } from "../hooks/useImpersonation";
import { useUnread } from "../hooks/useUnread";

function NavLink({
  to,
  active,
  badge,
  children,
}: {
  to: string;
  active: boolean;
  badge?: number;
  children: ReactNode;
}) {
  return (
    <Link
      to={to}
      className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition-colors ${
        active
          ? "bg-nav-active text-nav-active-fg"
          : "text-nav-fg hover:bg-nav-hover-bg hover:text-foreground"
      }`}
    >
      {children}
      <UnreadBadge count={badge ?? 0} className="ml-auto" />
    </Link>
  );
}

function InboxIcon() {
  return (
    <svg
      className="w-4 h-4 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      viewBox="0 0 24 24"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M3 8l7.89 5.26a2 2 0 002.22 0L21 8M5 19h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
      />
    </svg>
  );
}

function GroupIcon() {
  return (
    <svg
      className="w-4 h-4 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      viewBox="0 0 24 24"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"
      />
    </svg>
  );
}

function UsersIcon() {
  return (
    <svg
      className="w-4 h-4 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      viewBox="0 0 24 24"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z"
      />
    </svg>
  );
}

function SettingsIcon() {
  return (
    <svg
      className="w-4 h-4 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      viewBox="0 0 24 24"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
      />
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
      />
    </svg>
  );
}

export default function AppLayout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { impersonatingUser, isImpersonating } = useImpersonation();
  const { inboxTotal, groupUnreadById } = useUnread();
  const location = useLocation();
  const { groups } = useGroups();
  const headerEmail = impersonatingUser?.email ?? user?.email;
  const showAdminNav = user?.role === "admin" && !isImpersonating;
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [composeOpen, setComposeOpen] = useState(false);

  const isActive = (path: string) => location.pathname.startsWith(path);
  const isEmailRulesActive =
    location.pathname === "/email-rules" ||
    location.pathname === "/email-rules/";
  const isRuleExecutionLogActive = location.pathname.startsWith(
    "/email-rules/execution-log",
  );
  const isGroupManageActive = location.pathname.startsWith("/groups/manage");
  const isGroupActive = (groupId: string) =>
    location.pathname.startsWith(`/groups/${groupId}`) &&
    !location.pathname.startsWith("/groups/manage");
  const isUserAdminActive = location.pathname.startsWith("/admin/users");
  const isAuditActive = location.pathname.startsWith("/admin/audit");
  const isMaintenanceActive =
    location.pathname.startsWith("/admin/maintenance");

  const sidebar = (
    <nav className="flex flex-col flex-1 min-h-0 gap-1 p-3">
      <p className="text-xs uppercase tracking-wider text-label px-3 py-1 mt-1">
        Mailbox
      </p>
      <NavLink to="/mail" active={isActive("/mail")} badge={inboxTotal}>
        <InboxIcon />
        Inbox
      </NavLink>

      <p className="text-xs uppercase tracking-wider text-label px-3 py-1 mt-3">
        Automation
      </p>
      <NavLink to="/email-rules" active={isEmailRulesActive}>
        <Zap className="w-4 h-4 shrink-0" />
        Smart Rules
      </NavLink>
      <NavLink
        to="/email-rules/execution-log"
        active={isRuleExecutionLogActive}
      >
        <ScrollText className="w-4 h-4 shrink-0" />
        Execution log
      </NavLink>

      {groups.length > 0 && (
        <>
          <p className="text-xs uppercase tracking-wider text-label px-3 py-1 mt-3">
            Groups
          </p>
          {groups.map((g) => (
            <NavLink
              key={g.id}
              to={`/groups/${g.id}`}
              active={isGroupActive(g.id)}
              badge={groupUnreadById[g.id]}
            >
              <GroupIcon />
              <span className="truncate">{g.name}</span>
            </NavLink>
          ))}
        </>
      )}

      <div className="mt-auto pt-4 border-t border-border space-y-1">
        <p className="text-xs uppercase tracking-wider text-label px-3 py-1">
          Account
        </p>
        {showAdminNav && (
          <>
            <NavLink to="/admin/users" active={isUserAdminActive}>
              <UsersIcon />
              <span className="truncate">User management</span>
            </NavLink>
            <NavLink to="/groups/manage" active={isGroupManageActive}>
              <GroupIcon />
              <span className="truncate">Group management</span>
            </NavLink>
            <NavLink to="/admin/audit" active={isAuditActive}>
              <ScrollText className="w-4 h-4 shrink-0" />
              <span className="truncate">Audit &amp; logs</span>
            </NavLink>
            <NavLink to="/admin/maintenance" active={isMaintenanceActive}>
              <Wrench className="w-4 h-4 shrink-0" />
              <span className="truncate">Maintenance tools</span>
            </NavLink>
          </>
        )}
        <NavLink to="/settings" active={isActive("/settings")}>
          <SettingsIcon />
          Settings
        </NavLink>
      </div>
    </nav>
  );

  return (
    <div className="flex h-dvh max-h-dvh min-h-0 flex-col overflow-hidden">
      {/* Header */}
      <header className="relative z-30 border-b border-border bg-header backdrop-blur px-4 py-3 flex items-center justify-between gap-2 shrink-0">
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          {/* Mobile menu toggle */}
          <button
            type="button"
            className="lg:hidden text-muted-foreground hover:text-foreground p-1"
            onClick={() => setSidebarOpen((v) => !v)}
            aria-label="Toggle menu"
          >
            <svg
              className="w-5 h-5"
              fill="none"
              stroke="currentColor"
              strokeWidth={2}
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4 6h16M4 12h16M4 18h16"
              />
            </svg>
          </button>
          <Link
            to="/mail"
            className="flex items-center truncate font-display text-base leading-none text-heading sm:text-xl"
          >
            <span className="text-primary">Bizs</span> Agent Mail
          </Link>
        </div>
        {user && (
          <div className="flex shrink-0 items-center gap-2 text-sm sm:gap-4">
            <button
              type="button"
              onClick={() => setComposeOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-compose-border bg-compose-bg px-2.5 py-1.5 text-sm text-compose-fg hover:bg-compose-hover-bg hover:border-compose-hover-border"
            >
              <PenLine className="h-4 w-4 shrink-0" />
              <span className="hidden sm:inline">Compose</span>
            </button>
            <AccountMenu
              email={headerEmail}
              showAdminBadge={showAdminNav}
              onLogout={logout}
            />
            <div className="hidden items-center gap-4 sm:flex">
              <span
                className="text-muted-foreground truncate max-w-[200px]"
                title={headerEmail}
              >
                {headerEmail}
              </span>
              <ImpersonateControls />
              {showAdminNav && (
                <span className="text-xs bg-admin-badge-bg text-admin-badge-fg px-2 py-0.5 rounded-full shrink-0">
                  admin
                </span>
              )}
              <button
                type="button"
                onClick={logout}
                className="text-link hover:text-link-hover shrink-0"
              >
                Sign out
              </button>
            </div>
          </div>
        )}
      </header>

      <div className="flex flex-1 overflow-hidden">
        {/* Desktop sidebar */}
        <aside className="hidden h-full min-h-0 w-56 shrink-0 overflow-y-auto border-r border-border bg-sidebar lg:flex lg:flex-col">
          {sidebar}
        </aside>

        {/* Mobile sidebar overlay */}
        {sidebarOpen && (
          <div
            className="fixed inset-0 z-40 bg-overlay lg:hidden"
            onClick={() => setSidebarOpen(false)}
          >
            <aside
              className="absolute left-0 top-0 h-full w-56 overflow-y-auto border-r border-border bg-sidebar-mobile"
              onClick={(e) => e.stopPropagation()}
            >
              {sidebar}
            </aside>
          </div>
        )}

        {/* Main content */}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden overflow-y-hidden bg-background">
          {isImpersonating && impersonatingUser && (
            <p className="shrink-0 border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-center text-xs text-amber-900 dark:text-amber-100">
              Viewing mailbox as {impersonatingUser.email}
            </p>
          )}
          {children}
        </main>
      </div>

      {user && (
        <ComposeMailModal
          open={composeOpen}
          onClose={() => setComposeOpen(false)}
        />
      )}
    </div>
  );
}
