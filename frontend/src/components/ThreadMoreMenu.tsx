import { useEffect, useRef, useState } from "react";

type Props = {
  unread: boolean;
  onToggleUnread: () => void;
  onDelete?: () => void;
  disabled?: boolean;
};

/** Compact ⋯ menu for the reading pane (read/unread, optional delete). */
export default function ThreadMoreMenu({
  unread,
  onToggleUnread,
  onDelete,
  disabled,
}: Props) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    function onPointerDown(e: PointerEvent) {
      if (ref.current && !ref.current.contains(e.target as Node))
        setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);

  return (
    <div className="relative shrink-0" ref={ref}>
      <button
        type="button"
        className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-menu-hover hover:text-foreground disabled:opacity-40"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label="More actions"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
      >
        <span
          className="block px-0.5 text-xl leading-none tracking-tight"
          aria-hidden
        >
          ⋯
        </span>
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 z-20 mt-0.5 min-w-[11rem] rounded-lg border border-dropdown-border bg-dropdown py-1 shadow-xl"
        >
          <button
            type="button"
            role="menuitem"
            className="flex w-full px-3 py-2 text-left text-sm text-foreground hover:bg-menu-hover disabled:opacity-50"
            disabled={disabled}
            onClick={() => {
              setOpen(false);
              onToggleUnread();
            }}
          >
            {unread ? "Mark as read" : "Mark as unread"}
          </button>
          {onDelete ? (
            <button
              type="button"
              role="menuitem"
              className="flex w-full px-3 py-2 text-left text-sm text-red-600 hover:bg-menu-hover disabled:opacity-50"
              disabled={disabled}
              onClick={() => {
                setOpen(false);
                onDelete();
              }}
            >
              Delete conversation
            </button>
          ) : null}
        </div>
      )}
    </div>
  );
}
