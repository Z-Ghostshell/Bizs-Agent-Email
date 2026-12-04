import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useUi } from "../contexts/uiContext";
import * as api from "../services/api";
import type { ImpersonationTargetOut } from "../types";
import { useAuth } from "../hooks/useAuth";
import { ImpersonationContext } from "./impersonationContext";

export function ImpersonationProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const { user, ready } = useAuth();
  const { confirm, toast } = useUi();
  const navigate = useNavigate();
  const [targets, setTargets] = useState<ImpersonationTargetOut[]>([]);
  const [impersonatingUser, setImpersonatingUser] =
    useState<ImpersonationTargetOut | null>(null);

  const refreshTargets = useCallback(async () => {
    if (!api.getToken()) {
      setTargets([]);
      setImpersonatingUser(null);
      return;
    }
    try {
      const list = await api.fetchImpersonationTargets();
      setTargets(list);
      const storedId = api.getImpersonateUserId();
      if (storedId) {
        const match = list.find((t) => t.id === storedId);
        if (match) setImpersonatingUser(match);
        else {
          api.setImpersonateUserId(null);
          setImpersonatingUser(null);
        }
      } else {
        setImpersonatingUser(null);
      }
    } catch {
      setTargets([]);
    }
  }, []);

  useEffect(() => {
    if (!ready || !user) {
      setTargets([]);
      setImpersonatingUser(null);
      return;
    }
    void refreshTargets();
  }, [ready, user, refreshTargets]);

  useEffect(() => {
    const onRevoked = () => {
      setImpersonatingUser(null);
      toast("Impersonation ended (access was revoked)", "info");
      void navigate("/mail");
    };
    window.addEventListener(api.IMPERSONATION_REVOKED_EVENT, onRevoked);
    return () =>
      window.removeEventListener(api.IMPERSONATION_REVOKED_EVENT, onRevoked);
  }, [navigate, toast]);

  const startImpersonation = useCallback(
    async (target: ImpersonationTargetOut) => {
      const ok = await confirm({
        title: "Impersonate account",
        message: `You will view and send mail as ${target.email}. Your login session stays as you.`,
        confirmLabel: "Impersonate",
      });
      if (!ok) return;
      api.setImpersonateUserId(target.id);
      setImpersonatingUser(target);
      void navigate("/mail");
    },
    [confirm, navigate],
  );

  const exitImpersonation = useCallback(() => {
    api.setImpersonateUserId(null);
    setImpersonatingUser(null);
    void navigate("/mail");
  }, [navigate]);

  const impersonationKey = impersonatingUser?.id ?? "";

  const value = useMemo(
    () => ({
      targets,
      impersonatingUser,
      isImpersonating: impersonatingUser !== null,
      impersonationKey,
      refreshTargets,
      startImpersonation,
      exitImpersonation,
    }),
    [
      targets,
      impersonatingUser,
      impersonationKey,
      refreshTargets,
      startImpersonation,
      exitImpersonation,
    ],
  );

  return (
    <ImpersonationContext.Provider value={value}>
      {children}
    </ImpersonationContext.Provider>
  );
}
