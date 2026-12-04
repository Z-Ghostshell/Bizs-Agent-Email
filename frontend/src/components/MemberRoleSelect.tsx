import { ChevronDown } from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";

export function RoleBadge({ role }: { role: string }) {
  const colour: Record<string, string> = {
    owner: "bg-nav-active text-nav-active-fg",
    manager: "bg-blue-500/20 text-blue-700",
    member: "bg-secondary text-secondary-foreground",
    viewer: "bg-inactive-badge-bg text-inactive-badge-fg",
  };
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${colour[role] ?? "bg-secondary text-secondary-foreground"}`}
    >
      {role}
    </span>
  );
}

type MemberRoleSelectProps = {
  value: string;
  onChange: (role: string) => void;
  options: readonly string[];
  disabled?: boolean;
  /** Tighter padding for inline row editing */
  compact?: boolean;
  /** Wider trigger on add-member row */
  className?: string;
  "aria-label"?: string;
};

export function MemberRoleSelect({
  value,
  onChange,
  options,
  disabled = false,
  compact = false,
  className = "",
  "aria-label": ariaLabel = "Role",
}: MemberRoleSelectProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const [menuPos, setMenuPos] = useState<{
    top: number;
    left: number;
    width: number;
  } | null>(null);

  const updatePosition = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    setMenuPos({
      top: r.bottom + 4,
      left: r.left,
      width: Math.max(r.width, 140),
    });
  }, []);

  useLayoutEffect(() => {
    if (open) updatePosition();
  }, [open, value, options, updatePosition]);

  useEffect(() => {
    if (!open) return;
    function onScrollResize() {
      setOpen(false);
    }
    window.addEventListener("scroll", onScrollResize, true);
    window.addEventListener("resize", onScrollResize);
    return () => {
      window.removeEventListener("scroll", onScrollResize, true);
      window.removeEventListener("resize", onScrollResize);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onDocDown(e: MouseEvent) {
      const t = e.target as Node;
      if (triggerRef.current?.contains(t)) return;
      if (menuRef.current?.contains(t)) return;
      setOpen(false);
    }
    const id = requestAnimationFrame(() => {
      document.addEventListener("mousedown", onDocDown);
    });
    return () => {
      cancelAnimationFrame(id);
      document.removeEventListener("mousedown", onDocDown);
    };
  }, [open]);

  const pad = compact ? "min-h-[34px] px-2 py-1" : "min-h-[42px] px-3 py-2";
  const triggerText = compact ? "text-xs" : "text-sm";

  const menu =
    open &&
    menuPos &&
    createPortal(
      <ul
        ref={menuRef}
        role="listbox"
        aria-label={ariaLabel}
        className="fixed z-[200] max-h-60 overflow-y-auto rounded-lg border border-border bg-card py-1 shadow-xl ring-1 ring-black/5"
        style={{
          top: menuPos.top,
          left: menuPos.left,
          width: menuPos.width,
          minWidth: 140,
        }}
      >
        {options.map((r) => (
          <li key={r}>
            <button
              type="button"
              role="option"
              aria-selected={r === value}
              className={`w-full px-3 py-2.5 text-left text-sm capitalize text-foreground transition-colors hover:bg-secondary/80 sm:py-2 ${
                r === value ? "bg-secondary/60 font-medium" : ""
              }`}
              onClick={() => {
                onChange(r);
                setOpen(false);
              }}
            >
              {r}
            </button>
          </li>
        ))}
      </ul>,
      document.body,
    );

  return (
    <div className={`relative inline-block min-w-0 ${className}`}>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-haspopup="listbox"
        className={`flex w-full min-w-[8rem] items-center justify-between gap-2 rounded-lg border border-input-border bg-input text-left text-foreground shadow-sm transition-colors hover:bg-input/90 focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 ${pad}`}
        onClick={() => {
          if (disabled) return;
          if (!open) {
            updatePosition();
            setOpen(true);
          } else {
            setOpen(false);
          }
        }}
      >
        <span
          className={`min-w-0 flex-1 truncate text-left capitalize text-foreground ${triggerText}`}
        >
          {value}
        </span>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-180" : ""}`}
          aria-hidden
        />
      </button>
      {menu}
    </div>
  );
}
