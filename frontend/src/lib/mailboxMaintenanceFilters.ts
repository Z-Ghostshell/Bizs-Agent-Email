export type MailboxMaintenanceTab = "users" | "groups";
export type DomainFilter = "all" | string;

export type MailboxMaintenanceRow = {
  email: string;
  name: string | null;
  mailbox_addresses: string[];
  domain: string;
};

export function matchesDomainFilter(
  domain: string,
  filter: DomainFilter,
): boolean {
  return filter === "all" || domain === filter;
}

export function matchesMailboxMaintenanceSearch(
  q: string,
  row: Pick<MailboxMaintenanceRow, "email" | "name" | "mailbox_addresses">,
): boolean {
  if (!q) return true;
  if (row.email.toLowerCase().includes(q)) return true;
  if ((row.name ?? "").toLowerCase().includes(q)) return true;
  return row.mailbox_addresses.some((addr) => addr.toLowerCase().includes(q));
}

export function filterMailboxMaintenanceTargets<
  T extends MailboxMaintenanceRow,
>(rows: T[], search: string, domainFilter: DomainFilter): T[] {
  const q = search.trim().toLowerCase();
  return rows.filter(
    (row) =>
      matchesDomainFilter(row.domain, domainFilter) &&
      matchesMailboxMaintenanceSearch(q, row),
  );
}
