import React, { useCallback, useEffect, useMemo, useState } from "react";
import * as api from "../services/api";
import type { UserOut } from "../types";
import { AuthContext } from "./authContext";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!api.getToken()) {
        if (!cancelled) setReady(true);
        return;
      }
      try {
        const me = await api.fetchMe();
        if (!cancelled) setUser(me);
      } catch {
        api.setToken(null);
      } finally {
        if (!cancelled) setReady(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api.login(email, password);
    api.setToken(res.access_token);
    api.setImpersonateUserId(null);
    setUser(res.user);
  }, []);

  const loginWithExchangeToken = useCallback(async (token: string) => {
    const res = await api.exchangeLoginToken(token);
    api.setToken(res.access_token);
    api.setImpersonateUserId(null);
    setUser(res.user);
  }, []);

  const logout = useCallback(() => {
    api.setToken(null);
    api.setImpersonateUserId(null);
    setUser(null);
  }, []);

  const value = useMemo(
    () => ({ user, ready, login, loginWithExchangeToken, logout }),
    [user, ready, login, loginWithExchangeToken, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
