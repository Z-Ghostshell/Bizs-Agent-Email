export const THEME_STORAGE_KEY = "hysp-mail-theme";

export type ThemeId = "light" | "dark" | "sepia";

export const THEMES: { id: ThemeId; label: string }[] = [
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
  { id: "sepia", label: "Sepia" },
];

export function parseThemeId(raw: string | null): ThemeId {
  if (raw === "light" || raw === "dark" || raw === "sepia") return raw;
  return "light";
}
