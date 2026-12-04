import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import type { MailboxLabelStyles } from "../mailboxColors";
import UnreadBadge from "./UnreadBadge";

export type MailboxTabKey = "all" | "primary" | string;

export type MailboxTabOption = {
  key: MailboxTabKey;
  label: string;
  styles: MailboxLabelStyles;
  unreadCount?: number;
};

type Props = {
  options: MailboxTabOption[];
  activeTab: MailboxTabKey;
  onSelect: (key: MailboxTabKey) => void;
};

/** Mobile mailbox filter: All / primary / aliases in a dropdown. */
export default function MailboxTabMenu({
  options,
  activeTab,
  onSelect,
}: Props) {
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const activeOption = options.find((o) => o.key === activeTab) ?? options[0];
  const canOpen = options.length > 1;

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

  if (!activeOption) return null;

  return (
    <div
      className="relative shrink-0 border-b border-border sm:hidden"
      ref={menuRef}
    >
      <button
        type="button"
        disabled={!canOpen}
        onClick={() => canOpen && setOpen((v) => !v)}
        className={`flex w-full items-center justify-between gap-2 px-4 py-3 text-left text-sm leading-snug transition-colors ${
          activeOption.styles.tabActive
        } ${canOpen ? "hover:opacity-90" : "cursor-default"}`}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label="Mailbox filter"
        title={activeOption.label}
      >
        <span className="min-w-0 truncate">{activeOption.label}</span>
        <span className="flex shrink-0 items-center gap-2">
          <UnreadBadge count={activeOption.unreadCount ?? 0} />
          {canOpen && (
            <ChevronDown
              className={`h-4 w-4 shrink-0 transition-transform ${open ? "rotate-180" : ""}`}
              aria-hidden
            />
          )}
        </span>
      </button>
      {open && canOpen && (
        <ul
          role="listbox"
          className="absolute left-0 right-0 top-full z-10 max-h-[min(50vh,320px)] overflow-y-auto border-b border-dropdown-border bg-dropdown py-1 shadow-lg"
        >
          {options.map((opt) => {
            const selected = opt.key === activeTab;
            return (
              <li key={opt.key}>
                <button
                  type="button"
                  role="option"
                  aria-selected={selected}
                  className={`flex w-full items-center gap-2 px-4 py-2.5 text-left text-sm leading-snug transition-colors ${
                    selected
                      ? opt.styles.tabActive
                      : `${opt.styles.tabIdle} hover:bg-dropdown-hover`
                  }`}
                  title={opt.label}
                  onClick={() => {
                    setOpen(false);
                    onSelect(opt.key);
                  }}
                >
                  <span className="min-w-0 flex-1 truncate">{opt.label}</span>
                  <UnreadBadge count={opt.unreadCount ?? 0} />
                  {selected ? (
                    <Check className="h-4 w-4 shrink-0" aria-hidden />
                  ) : null}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
