/** Must match the API `MAIL_GROUP_DOMAIN` (default in backend: bizs.dev). */
export const MAIL_GROUP_DOMAIN: string =
  (import.meta.env as { VITE_MAIL_GROUP_DOMAIN?: string })
    .VITE_MAIL_GROUP_DOMAIN ?? "bizs.dev";

/** Return lowercase domain part of an email address. */
export function domainOf(email: string): string {
  const normalized = email.trim().toLowerCase();
  const i = normalized.lastIndexOf("@");
  if (i < 0) return "";
  return normalized.slice(i + 1);
}

/**
 * Build full address from user-entered local part only.
 * Returns null if empty or if the value looks like a full address (contains "@").
 */
export function fullEmailFromLocalPart(
  localPart: string,
  domain: string,
): string | null {
  const s = localPart.trim().toLowerCase();
  const dom = domain.trim().toLowerCase();
  if (!s || !dom) return null;
  if (s.includes("@")) return null;
  return `${s}@${dom}`;
}

/** @deprecated Use fullEmailFromLocalPart(localPart, MAIL_GROUP_DOMAIN) */
export function fullAliasEmailFromLocalPart(localPart: string): string | null {
  return fullEmailFromLocalPart(localPart, MAIL_GROUP_DOMAIN);
}

export function getApiUrl(): string {
  if (typeof window !== "undefined" && window.config?.apiUrl) {
    return window.config.apiUrl;
  }
  return "http://localhost:8010";
}
