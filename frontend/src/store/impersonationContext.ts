import { createContext } from "react";
import type { ImpersonationTargetOut } from "../types";

export type ImpersonationState = {
  targets: ImpersonationTargetOut[];
  impersonatingUser: ImpersonationTargetOut | null;
  isImpersonating: boolean;
  impersonationKey: string;
  refreshTargets: () => Promise<void>;
  startImpersonation: (target: ImpersonationTargetOut) => Promise<void>;
  exitImpersonation: () => void;
};

export const ImpersonationContext = createContext<ImpersonationState | null>(
  null,
);
