export type TimePreset = "1d" | "7d" | "30d" | "all" | "custom";

export function resolveBackfillTimeRange(
  preset: TimePreset,
  customFrom: string,
  customTo: string,
): { since?: string; until?: string } {
  const now = new Date();
  if (preset === "all") {
    return {};
  }
  if (preset === "custom") {
    if (!customFrom && !customTo) return {};
    const since = customFrom ? new Date(`${customFrom}T00:00:00`) : undefined;
    const until = customTo ? new Date(`${customTo}T23:59:59.999`) : undefined;
    return {
      since:
        since && !Number.isNaN(since.getTime())
          ? since.toISOString()
          : undefined,
      until:
        until && !Number.isNaN(until.getTime())
          ? until.toISOString()
          : undefined,
    };
  }
  const days = preset === "1d" ? 1 : preset === "7d" ? 7 : 30;
  const since = new Date(now.getTime() - days * 24 * 60 * 60 * 1000);
  return { since: since.toISOString(), until: now.toISOString() };
}

export function timePresetLabel(preset: TimePreset): string {
  if (preset === "custom") return "Custom";
  if (preset === "all") return "All";
  return `Last ${preset}`;
}

export function localDateInputValue(date = new Date()): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function presetButtonClass(active: boolean): string {
  return [
    "inline-flex h-8 items-center justify-center rounded-md px-2.5 text-xs font-medium border transition-colors",
    active
      ? "border-primary bg-primary/10 text-foreground"
      : "border-border bg-secondary/50 text-muted-foreground hover:text-foreground",
  ].join(" ");
}
