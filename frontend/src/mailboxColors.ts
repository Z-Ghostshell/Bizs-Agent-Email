/**
 * Stable colors for primary mailbox vs aliases (tabs + thread badges on "All").
 * Styles are split by theme: light/sepia use high-contrast text on tinted fills;
 * dark keeps lighter text for dark surfaces.
 */

import type { ThemeId } from "./theme/constants";

export type MailboxLabelStyles = {
  /** Compact row badge in thread list */
  thread: string;
  tabIdle: string;
  tabActive: string;
};

/* ─── Dark (original: light text on dark UI) ─────────────────────────────── */

const MAILBOX_STYLES_DARK: ReadonlyArray<MailboxLabelStyles> = [
  {
    thread:
      "rounded border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 text-[11px] font-medium text-amber-200",
    tabIdle: "text-amber-400/80 hover:bg-amber-500/10",
    tabActive: "bg-amber-500/20 text-amber-100",
  },
  {
    thread:
      "rounded border border-emerald-500/35 bg-emerald-500/12 px-1.5 py-0.5 text-[11px] font-medium text-emerald-200",
    tabIdle: "text-emerald-400/80 hover:bg-emerald-500/10",
    tabActive: "bg-emerald-500/20 text-emerald-100",
  },
  {
    thread:
      "rounded border border-sky-500/35 bg-sky-500/12 px-1.5 py-0.5 text-[11px] font-medium text-sky-200",
    tabIdle: "text-sky-400/80 hover:bg-sky-500/10",
    tabActive: "bg-sky-500/20 text-sky-100",
  },
  {
    thread:
      "rounded border border-violet-500/35 bg-violet-500/12 px-1.5 py-0.5 text-[11px] font-medium text-violet-200",
    tabIdle: "text-violet-400/80 hover:bg-violet-500/10",
    tabActive: "bg-violet-500/20 text-violet-100",
  },
  {
    thread:
      "rounded border border-rose-500/35 bg-rose-500/12 px-1.5 py-0.5 text-[11px] font-medium text-rose-200",
    tabIdle: "text-rose-400/80 hover:bg-rose-500/10",
    tabActive: "bg-rose-500/20 text-rose-100",
  },
  {
    thread:
      "rounded border border-cyan-500/35 bg-cyan-500/12 px-1.5 py-0.5 text-[11px] font-medium text-cyan-200",
    tabIdle: "text-cyan-400/80 hover:bg-cyan-500/10",
    tabActive: "bg-cyan-500/20 text-cyan-100",
  },
];

const ALL_TAB_DARK: MailboxLabelStyles = {
  thread:
    "rounded border border-slate-500/35 bg-slate-600/20 px-1.5 py-0.5 text-[11px] font-medium text-slate-300",
  tabIdle: "text-slate-400 hover:bg-slate-800/60",
  tabActive: "bg-slate-700/50 text-slate-100",
};

/* ─── Light: dark text on soft fills (WCAG-friendly on white/gray canvas) ─ */

const MAILBOX_STYLES_LIGHT: ReadonlyArray<MailboxLabelStyles> = [
  {
    thread:
      "rounded border border-amber-500/60 bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-950",
    tabIdle: "text-amber-900 hover:bg-amber-100",
    tabActive: "bg-amber-200 text-amber-950",
  },
  {
    thread:
      "rounded border border-emerald-500/60 bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-900",
    tabIdle: "text-emerald-900 hover:bg-emerald-50",
    tabActive: "bg-emerald-200 text-emerald-950",
  },
  {
    thread:
      "rounded border border-sky-500/60 bg-sky-100 px-1.5 py-0.5 text-[11px] font-medium text-sky-950",
    tabIdle: "text-sky-900 hover:bg-sky-100",
    tabActive: "bg-sky-200 text-sky-950",
  },
  {
    thread:
      "rounded border border-violet-500/60 bg-violet-100 px-1.5 py-0.5 text-[11px] font-medium text-violet-950",
    tabIdle: "text-violet-900 hover:bg-violet-100",
    tabActive: "bg-violet-200 text-violet-950",
  },
  {
    thread:
      "rounded border border-rose-500/60 bg-rose-100 px-1.5 py-0.5 text-[11px] font-medium text-rose-950",
    tabIdle: "text-rose-900 hover:bg-rose-100",
    tabActive: "bg-rose-200 text-rose-950",
  },
  {
    thread:
      "rounded border border-cyan-500/60 bg-cyan-100 px-1.5 py-0.5 text-[11px] font-medium text-cyan-950",
    tabIdle: "text-cyan-900 hover:bg-cyan-100",
    tabActive: "bg-cyan-200 text-cyan-950",
  },
];

const ALL_TAB_LIGHT: MailboxLabelStyles = {
  thread:
    "rounded border border-slate-400/70 bg-slate-200/90 px-1.5 py-0.5 text-[11px] font-medium text-slate-900",
  tabIdle: "text-slate-700 hover:bg-slate-200/90",
  tabActive: "bg-slate-300 text-slate-950",
};

/* ─── Sepia: same slot contrast as light; “All” uses stone for warm paper UI ─ */

const MAILBOX_STYLES_SEPIA: ReadonlyArray<MailboxLabelStyles> = [
  {
    thread:
      "rounded border border-amber-700/50 bg-amber-100/95 px-1.5 py-0.5 text-[11px] font-medium text-amber-950",
    tabIdle: "text-amber-950 hover:bg-amber-100/90",
    tabActive: "bg-amber-200/95 text-amber-950",
  },
  {
    thread:
      "rounded border border-emerald-700/45 bg-emerald-100/90 px-1.5 py-0.5 text-[11px] font-medium text-emerald-950",
    tabIdle: "text-emerald-950 hover:bg-emerald-100/85",
    tabActive: "bg-emerald-200/90 text-emerald-950",
  },
  {
    thread:
      "rounded border border-sky-700/45 bg-sky-100/90 px-1.5 py-0.5 text-[11px] font-medium text-sky-950",
    tabIdle: "text-sky-950 hover:bg-sky-100/85",
    tabActive: "bg-sky-200/90 text-sky-950",
  },
  {
    thread:
      "rounded border border-violet-700/45 bg-violet-100/90 px-1.5 py-0.5 text-[11px] font-medium text-violet-950",
    tabIdle: "text-violet-950 hover:bg-violet-100/85",
    tabActive: "bg-violet-200/90 text-violet-950",
  },
  {
    thread:
      "rounded border border-rose-700/45 bg-rose-100/90 px-1.5 py-0.5 text-[11px] font-medium text-rose-950",
    tabIdle: "text-rose-950 hover:bg-rose-100/85",
    tabActive: "bg-rose-200/90 text-rose-950",
  },
  {
    thread:
      "rounded border border-cyan-700/45 bg-cyan-100/90 px-1.5 py-0.5 text-[11px] font-medium text-cyan-950",
    tabIdle: "text-cyan-950 hover:bg-cyan-100/85",
    tabActive: "bg-cyan-200/90 text-cyan-950",
  },
];

const ALL_TAB_SEPIA: MailboxLabelStyles = {
  thread:
    "rounded border border-stone-500/60 bg-stone-300/80 px-1.5 py-0.5 text-[11px] font-medium text-stone-950",
  tabIdle: "text-stone-800 hover:bg-stone-200/95",
  tabActive: "bg-stone-400/90 text-stone-950",
};

function stylesForTheme(theme: ThemeId): ReadonlyArray<MailboxLabelStyles> {
  if (theme === "dark") return MAILBOX_STYLES_DARK;
  if (theme === "sepia") return MAILBOX_STYLES_SEPIA;
  return MAILBOX_STYLES_LIGHT;
}

function allTabForTheme(theme: ThemeId): MailboxLabelStyles {
  if (theme === "dark") return ALL_TAB_DARK;
  if (theme === "sepia") return ALL_TAB_SEPIA;
  return ALL_TAB_LIGHT;
}

export function mailboxSlotIndex(
  mailboxEmail: string,
  primaryEmail: string,
  aliasEmails: string[],
): number {
  const e = mailboxEmail.toLowerCase();
  const p = primaryEmail.toLowerCase();
  if (e === p) return 0;
  const sorted = [...aliasEmails].map((a) => a.toLowerCase()).sort();
  const i = sorted.indexOf(e);
  if (i >= 0) return 1 + i;
  return 0;
}

export function mailboxStyleForEmail(
  mailboxEmail: string,
  primaryEmail: string,
  aliasEmails: string[],
  theme: ThemeId,
): MailboxLabelStyles {
  const idx = mailboxSlotIndex(mailboxEmail, primaryEmail, aliasEmails);
  const styles = stylesForTheme(theme);
  return styles[idx % styles.length]!;
}

export function allTabStyles(theme: ThemeId): MailboxLabelStyles {
  return allTabForTheme(theme);
}
