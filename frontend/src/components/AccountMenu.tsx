import { useEffect, useRef, useState } from "react";
import { LogOut, User } from "lucide-react";
import { useImpersonation } from "../hooks/useImpersonation";
import UnreadBadge from "./UnreadBadge";

type Props = {
  email: string | undefined;
  showAdminBadge: boolean;
  onLogout: () => void;
};

/** Mobile account menu: email, admin badge, impersonation, sign out. */
export default function AccountMenu({
  email,
  showAdminBadge,
  onLogout,
}: Props) {
  const {
    targets,
    impersonatingUser,
    isImpersonating,
    startImpersonation,
    exitImpersonation,
  } = useImpersonation();
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    function onPointerDown(e: PointerEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);

  const showImpersonateList = !isImpersonating && targets.length > 0;
  const targetsUnreadTotal = targets.reduce(
    (sum, t) => sum + (t.unread_count ?? 0),
    0,
  );

  return (
    <div className="relative shrink-0 sm:hidden" ref={menuRef}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="relative inline-flex items-center justify-center rounded-lg border border-border bg-secondary p-1.5 text-foreground hover:bg-nav-hover-bg"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label="Account menu"
      >
        <User className="h-4 w-4" />
        {showImpersonateList ? (
          <UnreadBadge
            count={targetsUnreadTotal}
            className="absolute -right-1.5 -top-1.5"
          />
        ) : null}
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 top-full z-50 mt-1 min-w-[240px] max-w-[min(280px,calc(100vw-2rem))] rounded-lg border border-dropdown-border bg-dropdown py-1 shadow-xl"
        >
          {email && (
            <div className="border-b border-border px-3 py-2.5">
              <p className="truncate text-sm text-foreground" title={email}>
                {email}
              </p>
              {showAdminBadge && (
                <span className="mt-1.5 inline-flex text-xs bg-admin-badge-bg text-admin-badge-fg px-2 py-0.5 rounded-full">
                  admin
                </span>
              )}
            </div>
          )}

          {isImpersonating && impersonatingUser && (
            <button
              type="button"
              role="menuitem"
              className="flex w-full px-3 py-2.5 text-left text-sm font-medium text-amber-800 dark:text-amber-200 hover:bg-dropdown-hover"
              onClick={() => {
                setOpen(false);
                exitImpersonation();
              }}
            >
              Exit impersonation
            </button>
          )}

          {showImpersonateList && (
            <>
              <p className="px-3 pt-2 pb-1 text-xs uppercase tracking-wider text-label">
                Impersonate
              </p>
              {targets.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="menuitem"
                  className="flex w-full items-start justify-between gap-3 px-3 py-2 text-left text-sm text-foreground hover:bg-dropdown-hover"
                  onClick={() => {
                    setOpen(false);
                    void startImpersonation(t);
                  }}
                >
                  <span className="min-w-0">
                    <span className="block w-full truncate font-medium">
                      {t.email}
                    </span>
                    {t.name ? (
                      <span className="block w-full truncate text-xs text-muted-foreground">
                        {t.name}
                      </span>
                    ) : null}
                  </span>
                  <UnreadBadge count={t.unread_count ?? 0} className="mt-0.5" />
                </button>
              ))}
            </>
          )}

          <button
            type="button"
            role="menuitem"
            className="flex w-full items-center gap-2 border-t border-border px-3 py-2.5 text-left text-sm text-link hover:bg-dropdown-hover hover:text-link-hover"
            onClick={() => {
              setOpen(false);
              onLogout();
            }}
          >
            <LogOut className="h-4 w-4 shrink-0" />
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
