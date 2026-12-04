/** Parse a stored From header like `Name <addr@x>` or bare `addr@x`. */
export function parseFromAddressHeader(raw: string): {
  email: string;
  displayName: string | null;
} {
  const trimmed = raw.trim();
  const m = trimmed.match(/^(?:(.+?)\s*)<([^>]+)>$/);
  if (m) {
    let namePart = m[1].trim();
    if (
      namePart.startsWith('"') &&
      namePart.endsWith('"') &&
      namePart.length >= 2
    ) {
      namePart = namePart.slice(1, -1);
    }
    return { email: m[2].trim(), displayName: namePart || null };
  }
  return { email: trimmed, displayName: null };
}

/** Human-readable `Name <email>` or bare email for mail headers. */
export function formatMailAddress(raw: string): string {
  const { email, displayName } = parseFromAddressHeader(raw);
  if (displayName) return `${displayName} <${email}>`;
  return email;
}
