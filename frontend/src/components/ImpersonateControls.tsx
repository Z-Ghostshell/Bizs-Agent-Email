import { useEffect, useRef, useState } from "react";
import { User } from "lucide-react";
import { useImpersonation } from "../hooks/useImpersonation";
import UnreadBadge from "./UnreadBadge";

export default function ImpersonateControls() {
  const {
    targets,
    impersonatingUser,
    isImpersonating,
    startImpersonation,
    exitImpersonation,
  } = useImpersonation();
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const targetsUnreadTotal = targets.reduce(
    (sum, t) => sum + (t.unread_count ?? 0),
    0,
  );

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  if (isImpersonating && impersonatingUser) {
    return (
      <button
        type="button"
        onClick={exitImpersonation}
        className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-xs font-medium text-amber-800 dark:text-amber-200 hover:bg-amber-500/20 shrink-0"
        title="Stop viewing this mailbox as another user"
      >
        Exit
      </button>
    );
  }

  if (targets.length === 0) return null;

  return (
    <div className="relative shrink-0" ref={menuRef}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="relative inline-flex items-center gap-1 rounded-lg border border-border bg-secondary px-2 py-1 text-xs font-medium text-foreground hover:bg-nav-hover-bg"
        aria-expanded={open}
        aria-haspopup="listbox"
        title="Impersonate another account"
      >
        <User className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">Impersonate</span>
        <UnreadBadge
          count={targetsUnreadTotal}
          className="absolute -right-1.5 -top-1.5"
        />
      </button>
      {open && (
        <ul
          role="listbox"
          className="absolute right-0 top-full z-50 mt-1 min-w-[220px] rounded-lg border border-border bg-card py-1 shadow-lg"
        >
          {targets.map((t) => (
            <li key={t.id}>
              <button
                type="button"
                role="option"
                className="flex w-full items-start justify-between gap-3 px-3 py-2 text-left text-sm text-foreground hover:bg-nav-hover-bg"
                onClick={() => {
                  setOpen(false);
                  void startImpersonation(t);
                }}
              >
                <span className="min-w-0">
                  <span className="block font-medium truncate">{t.email}</span>
                  {t.name ? (
                    <span className="block text-xs text-muted-foreground truncate">
                      {t.name}
                    </span>
                  ) : null}
                </span>
                <UnreadBadge count={t.unread_count ?? 0} className="mt-0.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
