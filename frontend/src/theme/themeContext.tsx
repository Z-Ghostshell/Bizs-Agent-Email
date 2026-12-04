import { createContext, useContext } from "react";
import type { ThemeId } from "./constants";

export type ThemeContextValue = {
  theme: ThemeId;
  setTheme: (t: ThemeId) => void;
};

export const ThemeContext = createContext<ThemeContextValue | null>(null);

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error("useTheme must be used within ThemeProvider");
  }
  return ctx;
}
