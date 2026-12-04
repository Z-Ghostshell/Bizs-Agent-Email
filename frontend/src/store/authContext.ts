import { createContext } from "react";
import type { UserOut } from "../types";

export type AuthState = {
  user: UserOut | null;
  ready: boolean;
  login: (email: string, password: string) => Promise<void>;
  loginWithExchangeToken: (token: string) => Promise<void>;
  logout: () => void;
};

export const AuthContext = createContext<AuthState | null>(null);
