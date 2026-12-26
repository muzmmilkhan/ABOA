import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  api,
  setAccessToken,
  setUnauthorizedHandler,
  unwrap,
  type AuthConfig,
  type Me,
} from "../api/client";
import { oidcManager } from "./oidc";

const DEV_TOKEN_KEY = "aboa.devToken";

type Status = "loading" | "anonymous" | "authenticated";

interface AuthValue {
  status: Status;
  config: AuthConfig | null;
  me: Me | null;
  token: string | null;
  loginDev: (email: string) => Promise<void>;
  loginOidc: () => Promise<void>;
  completeOidcLogin: () => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [token, setToken] = useState<string | null>(null);

  const reset = useCallback(() => {
    sessionStorage.removeItem(DEV_TOKEN_KEY);
    setAccessToken(null);
    setToken(null);
    setMe(null);
    setStatus("anonymous");
  }, []);

  const adopt = useCallback(
    async (accessToken: string) => {
      setAccessToken(accessToken);
      try {
        setMe(await unwrap(api.GET("/api/v1/auth/me")));
        setToken(accessToken);
        setStatus("authenticated");
      } catch (err) {
        reset();
        throw err;
      }
    },
    [reset],
  );

  useEffect(() => {
    setUnauthorizedHandler(reset);
    let cancelled = false;
    (async () => {
      try {
        const cfg = await unwrap(api.GET("/api/v1/auth/config"));
        if (cancelled) return;
        setConfig(cfg);
        const saved =
          cfg.mode === "dev"
            ? sessionStorage.getItem(DEV_TOKEN_KEY)
            : ((await oidcManager(cfg).getUser())?.access_token ?? null);
        if (saved) await adopt(saved);
        else setStatus("anonymous");
      } catch {
        if (!cancelled) setStatus("anonymous");
      }
    })();
    return () => {
      cancelled = true;
      setUnauthorizedHandler(null);
    };
  }, [adopt, reset]);

  const value = useMemo<AuthValue>(
    () => ({
      status,
      config,
      me,
      token,
      async loginDev(email) {
        const { access_token } = await unwrap(
          api.POST("/api/v1/auth/dev-login", { body: { email } }),
        );
        sessionStorage.setItem(DEV_TOKEN_KEY, access_token);
        await adopt(access_token);
      },
      async loginOidc() {
        if (config) await oidcManager(config).signinRedirect();
      },
      async completeOidcLogin() {
        if (!config) return;
        const user = await oidcManager(config).signinRedirectCallback();
        await adopt(user.access_token);
      },
      async logout() {
        const oidc = config?.mode === "oidc";
        reset();
        if (oidc && config) await oidcManager(config).signoutRedirect();
      },
    }),
    [status, config, me, token, adopt, reset],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
