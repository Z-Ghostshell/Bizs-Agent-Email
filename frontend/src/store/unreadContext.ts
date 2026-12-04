import { createContext } from "react";

export const THREAD_UNREAD_EVENT = "hysp-mail-thread-unread";
/** Inbox / group thread lists should refetch (unread counts changed or mail sent). */
export const THREADS_REFRESH_EVENT = "hysp-mail-threads-refresh";

export type ThreadUnreadDetail = {
  threadId: string;
  unread: boolean;
};

export function emitThreadUnread(threadId: string, unread: boolean) {
  window.dispatchEvent(
    new CustomEvent<ThreadUnreadDetail>(THREAD_UNREAD_EVENT, {
      detail: { threadId, unread },
    }),
  );
}

export function emitThreadsRefresh() {
  window.dispatchEvent(new Event(THREADS_REFRESH_EVENT));
}

export type UnreadState = {
  inboxTotal: number;
  byMailbox: Record<string, number>;
  groupUnreadById: Record<string, number>;
  refreshUnread: () => Promise<void>;
};

export const UnreadContext = createContext<UnreadState | null>(null);
