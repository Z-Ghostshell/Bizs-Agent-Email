import { useEffect, useRef, useState, type MouseEvent } from "react";
import { NavLink } from "react-router-dom";
import { Paperclip } from "lucide-react";
import type { ThreadSummary } from "../types";
import { mailboxStyleForEmail } from "../mailboxColors";
import { useTheme } from "../theme/themeContext";

interface Props {
  threads: ThreadSummary[];
  buildLink: (threadId: string) => string;
  title?: string;
  error?: string | null;
  /** When set, show a colored mailbox label on each row (personal inbox "All" tab). */
  mailboxBadges?: {
    primaryEmail: string;
    aliasEmails: string[];
  };
  /** Right-click actions. Delete is omitted when the caller cannot remove the thread. */
  threadMenu?: {
    onToggleUnread: (thread: ThreadSummary) => void;
    onDelete?: (thread: ThreadSummary) => void;
    busyId?: string | null;
  };
}

export default function ThreadList({
  threads,
  buildLink,
  title,
  error,
  mailboxBadges,
  threadMenu,
}: Props) {
  const { theme } = useTheme();
  const [contextMenu, setContextMenu] = useState<{
    thread: ThreadSummary;
    left: number;
    top: number;
  } | null>(null);

  function openContextMenu(event: MouseEvent, thread: ThreadSummary) {
    if (!threadMenu) return;
    event.preventDefault();
    const menuWidth = 176;
    const menuHeight = threadMenu.onDelete ? 88 : 44;
    setContextMenu({
      thread,
      left: Math.max(
        8,
        Math.min(event.clientX, window.innerWidth - menuWidth - 8),
      ),
      top: Math.max(
        8,
        Math.min(event.clientY, window.innerHeight - menuHeight - 8),
      ),
    });
  }

  return (
    <div className="flex min-h-0 w-full min-w-0 flex-1 flex-col overflow-hidden">
      {title && (
        <h1 className="font-display text-xl sm:text-2xl text-heading mb-3 px-3 pt-3 shrink-0 lg:pt-4">
          {title}
        </h1>
      )}
      {error && (
        <p className="text-red-500 mb-2 px-3 text-sm shrink-0">{error}</p>
      )}
      <ul
        className={`min-h-0 flex-1 list-none overflow-x-hidden overflow-y-auto overscroll-contain divide-y divide-divider ${
          title ? "" : "pt-2 sm:pt-3"
        }`}
      >
        {threads.length === 0 && !error && (
          <li className="p-6 text-muted-foreground text-center">
            No threads yet
          </li>
        )}
        {threads.map((t) => {
          const rowBadge =
            mailboxBadges && t.mailbox_address
              ? mailboxStyleForEmail(
                  t.mailbox_address,
                  mailboxBadges.primaryEmail,
                  mailboxBadges.aliasEmails,
                  theme,
                )
              : null;
          const preview = t.preview?.trim();
          return (
            <li key={t.id} onContextMenu={(event) => openContextMenu(event, t)}>
              <NavLink
                to={buildLink(t.id)}
                className={({ isActive }) =>
                  `block min-w-0 p-3 sm:p-4 transition-colors ${
                    isActive
                      ? "bg-thread-active border-l-2 border-l-thread-active-border pl-[calc(0.75rem-2px)] sm:pl-[calc(1rem-2px)]"
                      : t.unread
                        ? "border-l-2 border-l-transparent bg-thread-unread hover:bg-thread-unread-hover"
                        : "border-l-2 border-l-transparent hover:bg-thread-hover"
                  }`
                }
              >
                <div className="min-w-0 space-y-1.5">
                  <div className="flex min-w-0 items-baseline justify-between gap-2">
                    <span
                      className={`min-w-0 flex-1 line-clamp-2 ${
                        t.unread
                          ? "font-bold text-heading"
                          : "font-normal text-foreground"
                      }`}
                    >
                      {t.subject}
                    </span>
                    <time
                      dateTime={t.last_activity_at}
                      className={`shrink-0 whitespace-nowrap text-xs tabular-nums ${
                        t.unread
                          ? "font-semibold text-heading"
                          : "text-muted-foreground"
                      }`}
                    >
                      {new Date(t.last_activity_at).toLocaleString()}
                    </time>
                  </div>
                  <div className="flex min-w-0 gap-3">
                    <div className="min-w-0 flex-1">
                      {preview ? (
                        <p
                          className={`line-clamp-3 break-words text-sm leading-snug ${
                            t.unread
                              ? "font-medium text-foreground"
                              : "text-muted-foreground"
                          }`}
                        >
                          {preview}
                        </p>
                      ) : null}
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <p className="inline-flex items-center gap-1 text-xs text-muted-foreground tabular-nums">
                        {t.has_attachments ? (
                          <Paperclip
                            className="h-3.5 w-3.5 shrink-0"
                            aria-label="Has attachments"
                          />
                        ) : null}
                        <span>
                          {t.message_count}{" "}
                          {t.message_count === 1 ? "message" : "messages"}
                        </span>
                      </p>
                      {rowBadge && (
                        <span
                          className={`max-w-[min(100%,220px)] truncate ${rowBadge.thread}`}
                          title={t.mailbox_address ?? undefined}
                        >
                          {t.mailbox_address}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </NavLink>
            </li>
          );
        })}
      </ul>
      {threadMenu && contextMenu ? (
        <ThreadListContextMenu
          unread={Boolean(contextMenu.thread.unread)}
          left={contextMenu.left}
          top={contextMenu.top}
          disabled={threadMenu.busyId === contextMenu.thread.id}
          onClose={() => setContextMenu(null)}
          onToggleUnread={() => threadMenu.onToggleUnread(contextMenu.thread)}
          onDelete={
            threadMenu.onDelete
              ? () => threadMenu.onDelete?.(contextMenu.thread)
              : undefined
          }
        />
      ) : null}
    </div>
  );
}

function ThreadListContextMenu({
  unread,
  left,
  top,
  disabled,
  onClose,
  onToggleUnread,
  onDelete,
}: {
  unread: boolean;
  left: number;
  top: number;
  disabled?: boolean;
  onClose: () => void;
  onToggleUnread: () => void;
  onDelete?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    function onPointerDown(event: PointerEvent) {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose();
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("scroll", onClose, true);
    window.addEventListener("resize", onClose);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("scroll", onClose, true);
      window.removeEventListener("resize", onClose);
    };
  }, [onClose]);

  return (
    <div
      ref={ref}
      role="menu"
      className="fixed z-50 min-w-[11rem] rounded-lg border border-dropdown-border bg-dropdown py-1 shadow-xl"
      style={{ left, top }}
      onContextMenu={(event) => event.preventDefault()}
    >
      <button
        type="button"
        role="menuitem"
        className="flex w-full px-3 py-2 text-left text-sm text-foreground hover:bg-menu-hover disabled:opacity-50"
        disabled={disabled}
        onClick={() => {
          onClose();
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
            onClose();
            onDelete();
          }}
        >
          Delete conversation
        </button>
      ) : null}
    </div>
  );
}
