"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import * as client from "./api";
import type { Role, User } from "./api";

const RANK: Record<Role, number> = { viewer: 1, operator: 2, admin: 3 };

interface AuthState {
  status: "loading" | "signed-in" | "signed-out";
  user: User | null;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  can: (minimum: Role) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthState["status"]>("loading");
  const [expiresIn, setExpiresIn] = useState<number | null>(null);

  useEffect(() => {
    const stop = client.onSessionChange((session) => {
      setUser(session?.user ?? null);
      setExpiresIn(session?.expires_in ?? null);
      setStatus(session ? "signed-in" : "signed-out");
    });
    client.refreshSession(); // restore the login from the refresh cookie
    return () => {
      stop();
    };
  }, []);

  // Renew the access token a minute before it expires, so pages never see a 401.
  useEffect(() => {
    if (!expiresIn) return;
    const timer = setTimeout(() => client.refreshSession(), Math.max(expiresIn - 60, 30) * 1000);
    return () => clearTimeout(timer);
  }, [expiresIn]);

  const login = useCallback(async (email: string, password: string) => {
    const session = await client.login(email, password);
    return session.user;
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      status,
      user,
      login,
      logout: client.logout,
      can: (minimum: Role) => !!user && RANK[user.role] >= RANK[minimum],
    }),
    [status, user, login],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
