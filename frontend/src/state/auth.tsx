import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import {
  fetchMe,
  getToken,
  login as apiLogin,
  logout as apiLogout,
  register as apiRegister,
  setToken,
  setUnauthorizedHandler,
} from "../api/client";
import type { User } from "../api/types";

interface AuthState {
  user: User | null;
  /** True until we know whether a stored token is still valid (avoids flashing the login form). */
  loading: boolean;
  signIn: (email: string, password: string) => Promise<User>;
  signUp: (name: string, email: string, password: string) => Promise<User>;
  /** Revokes the session on the server (best effort), then forgets the token. */
  signOut: () => Promise<void>;
  /** Replace the stored token after a password change (the old one has just been revoked). */
  replaceToken: (token: string) => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(() => getToken() !== null);

  // Used when the server already said the session is over (401): nothing left to revoke.
  const forget = useCallback(() => {
    setToken(null);
    setUser(null);
    window.location.hash = "";
  }, []);

  const signOut = useCallback(async () => {
    try {
      await apiLogout();
    } catch {
      /* the token may already be invalid; either way this browser forgets it */
    }
    forget();
  }, [forget]);

  useEffect(() => {
    setUnauthorizedHandler(forget);
    return () => setUnauthorizedHandler(null);
  }, [forget]);

  // A stored token is re-checked with the server on every page load: the role and the account state come from
  // the database, never from the browser.
  useEffect(() => {
    if (getToken() === null) return;
    let cancelled = false;
    fetchMe()
      .then((me) => !cancelled && setUser(me))
      .catch(() => !cancelled && forget())
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [forget]);

  const signIn = useCallback(async (email: string, password: string) => {
    const { token } = await apiLogin(email, password);
    setToken(token);
    const me = await fetchMe();
    window.location.hash = ""; // start on the role's own home page, not wherever the last session ended
    setUser(me);
    return me;
  }, []);

  const signUp = useCallback(
    async (name: string, email: string, password: string) => {
      await apiRegister(name, email, password);
      return signIn(email, password);
    },
    [signIn],
  );

  const replaceToken = useCallback((token: string) => setToken(token), []);

  const value = useMemo(
    () => ({ user, loading, signIn, signUp, signOut, replaceToken }),
    [user, loading, signIn, signUp, signOut, replaceToken],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
