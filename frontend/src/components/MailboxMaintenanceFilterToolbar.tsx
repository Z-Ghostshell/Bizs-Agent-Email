import {
  presetButtonClass,
  timePresetLabel,
  type TimePreset,
} from "../utils/backfillTimeRange";
import type {
  DomainFilter,
  MailboxMaintenanceTab,
} from "../lib/mailboxMaintenanceFilters";

const TIME_PRESETS = ["1d", "7d", "30d", "all", "custom"] as const;

export type MailboxMaintenanceFilterToolbarProps = {
  tab: MailboxMaintenanceTab;
  onTabChange: (tab: MailboxMaintenanceTab) => void;
  search: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder?: string;
  supportedDomains: string[];
  domainFilter: DomainFilter;
  onDomainFilterChange: (filter: DomainFilter) => void;
  timePreset: TimePreset;
  onTimePresetChange: (preset: TimePreset) => void;
  customFrom: string;
  onCustomFromChange: (value: string) => void;
  customTo: string;
  onCustomToChange: (value: string) => void;
  children?: React.ReactNode;
};

export function AdminMailboxModalHeader({
  title,
  titleId,
  description,
}: {
  title: string;
  titleId?: string;
  description: string;
}) {
  return (
    <div className="shrink-0 border-b border-border px-4 py-3 sm:px-6">
      <h2 id={titleId} className="text-lg font-semibold text-foreground">
        {title}
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">{description}</p>
    </div>
  );
}

export default function MailboxMaintenanceFilterToolbar({
  tab,
  onTabChange,
  search,
  onSearchChange,
  searchPlaceholder = "Email or name",
  supportedDomains,
  domainFilter,
  onDomainFilterChange,
  timePreset,
  onTimePresetChange,
  customFrom,
  onCustomFromChange,
  customTo,
  onCustomToChange,
  children,
}: MailboxMaintenanceFilterToolbarProps) {
  return (
    <div className="shrink-0 space-y-3 border-b border-border px-4 py-3 sm:px-6">
      <div className="flex gap-2">
        <button
          type="button"
          className={presetButtonClass(tab === "users")}
          onClick={() => onTabChange("users")}
        >
          Users
        </button>
        <button
          type="button"
          className={presetButtonClass(tab === "groups")}
          onClick={() => onTabChange("groups")}
        >
          Groups
        </button>
      </div>

      {supportedDomains.length > 0 && (
        <div className="flex flex-col gap-1 text-xs">
          <span className="text-muted-foreground">Domain</span>
          <div className="flex flex-wrap items-center gap-1">
            <button
              type="button"
              className={presetButtonClass(domainFilter === "all")}
              onClick={() => onDomainFilterChange("all")}
            >
              All
            </button>
            {supportedDomains.map((dom) => (
              <button
                key={dom}
                type="button"
                className={presetButtonClass(domainFilter === dom)}
                onClick={() => onDomainFilterChange(dom)}
              >
                @{dom}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="space-y-1">
        <div className="hidden sm:flex sm:items-center sm:gap-4">
          <span className="min-w-[12rem] flex-1 text-xs text-muted-foreground">
            Search
          </span>
          <span className="text-xs text-muted-foreground">Time range</span>
        </div>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-4">
          <label className="flex min-w-[12rem] flex-1 flex-col gap-1">
            <span className="text-xs text-muted-foreground sm:hidden">
              Search
            </span>
            <input
              type="search"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder={searchPlaceholder}
              className="h-8 w-full rounded-lg border border-input-border bg-input px-3 text-sm text-foreground"
            />
          </label>
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground sm:hidden">
              Time range
            </span>
            <div className="flex flex-wrap items-center gap-1">
              {TIME_PRESETS.map((p) => (
                <button
                  key={p}
                  type="button"
                  className={presetButtonClass(timePreset === p)}
                  onClick={() => onTimePresetChange(p)}
                >
                  {timePresetLabel(p)}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {timePreset === "custom" && (
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">From</span>
            <input
              type="date"
              value={customFrom}
              onChange={(e) => onCustomFromChange(e.target.value)}
              className="h-8 rounded-lg border border-input-border bg-input px-3 text-sm"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">To</span>
            <input
              type="date"
              value={customTo}
              onChange={(e) => onCustomToChange(e.target.value)}
              className="h-8 rounded-lg border border-input-border bg-input px-3 text-sm"
            />
          </label>
        </div>
      )}

      {children}
    </div>
  );
}
