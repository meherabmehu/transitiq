/**
 * Operator session. A traffic, emergency or admin operator signs in with an access token issued
 * by whoever runs the server (see docs/deployment_guide.md). The token is checked against
 * GET /system/session, kept in sessionStorage for this tab only, and cleared when the server
 * rejects it. The backend authorises every request; the role here only decides which controls
 * are shown.
 */

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, api, getToken, onAuthRejected, setToken } from "@/api/client";
import { keys, useSession } from "@/api/queries";
import type { Role, SessionInfo } from "@/api/types";
import { live } from "@/api/ws";

interface SessionValue {
  role: Role;
  name: string | null;
  authenticated: boolean;
  authConfigured: boolean;
  loading: boolean;
  expired: boolean;
  signIn: (token: string) => Promise<void>;
  signOut: () => void;
  can: (need: Role | Role[]) => boolean;
  dismissExpired: () => void;
}

const Ctx = createContext<SessionValue | null>(null);

export const ROLE_LABEL: Record<Role, string> = {
  public: "Public viewer",
  traffic_operator: "Traffic operator",
  emergency_operator: "Emergency operator",
  admin: "Administrator",
};

export function SessionProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const session = useSession();
  const [expired, setExpired] = useState(false);

  const signOut = useCallback(() => {
    setToken(null);
    qc.setQueryData(keys.session, undefined);
    qc.invalidateQueries({ queryKey: keys.session });
    live.restart();
  }, [qc]);

  useEffect(
    () =>
      onAuthRejected(() => {
        if (!getToken()) return;
        setToken(null);
        setExpired(true);
        qc.invalidateQueries({ queryKey: keys.session });
        live.restart();
      }),
    [qc],
  );

  const signIn = useCallback(
    async (token: string) => {
      const clean = token.trim();
      if (!clean) throw new ApiError(400, "BAD_REQUEST", "Enter the access token.");
      setToken(clean);
      try {
        const info = await api<SessionInfo>("/system/session");
        if (!info.authenticated) throw new ApiError(401, "UNAUTHORIZED", "Token not recognised.");
        qc.setQueryData(keys.session, info);
        setExpired(false);
        live.restart();
      } catch (err) {
        setToken(null);
        qc.invalidateQueries({ queryKey: keys.session });
        throw err;
      }
    },
    [qc],
  );

  const value = useMemo<SessionValue>(() => {
    const info = session.data;
    const role: Role = info?.authenticated ? info.role : "public";
    return {
      role,
      name: info?.authenticated ? info.name : null,
      authenticated: Boolean(info?.authenticated),
      authConfigured: info?.auth_configured ?? true,
      loading: session.isLoading,
      expired,
      signIn,
      signOut,
      dismissExpired: () => setExpired(false),
      can: (need) => {
        const needs = Array.isArray(need) ? need : [need];
        if (needs.includes("public")) return true;
        if (role === "admin") return true;
        return needs.includes(role);
      },
    };
  }, [session.data, session.isLoading, expired, signIn, signOut]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): SessionValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside SessionProvider");
  return v;
}
