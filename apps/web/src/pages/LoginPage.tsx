import { useEffect, useRef, useState } from "react";
import { Navigate } from "react-router";
import { useAuth } from "../auth/AuthContext";
import { Button, ErrorAlert } from "../components/ui";

// Seeded by `python -m aboa_common.db.seed` (dev only).
const DEV_USERS = [
  "rep@aboa.local",
  "approver@aboa.local",
  "admin@aboa.local",
  "viewer@aboa.local",
  "auditor@aboa.local",
  "platform@aboa.local",
];

export function LoginPage() {
  const { status, config, loginDev, loginOidc } = useAuth();
  const [email, setEmail] = useState(DEV_USERS[0]);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (status === "authenticated") return <Navigate to="/workflows" replace />;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await loginDev(email);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50">
      <div className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="mb-1 text-xl font-semibold">Operations Control Center</h1>
        <p className="mb-6 text-sm text-slate-500">Sign in to ABOA</p>
        {config?.mode === "oidc" ? (
          <Button className="w-full" onClick={() => void loginOidc()}>
            Sign in with SSO
          </Button>
        ) : (
          <form onSubmit={(e) => void submit(e)} className="space-y-3">
            <label className="block text-sm">
              <span className="mb-1 block font-medium">Email (dev login)</span>
              <input
                className="w-full rounded border border-slate-300 px-2 py-1.5"
                type="email"
                list="dev-users"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
              <datalist id="dev-users">
                {DEV_USERS.map((u) => (
                  <option key={u} value={u} />
                ))}
              </datalist>
            </label>
            <ErrorAlert error={error} />
            <Button type="submit" className="w-full" disabled={busy || status === "loading"}>
              {busy ? "Signing in…" : "Sign in"}
            </Button>
            <p className="text-xs text-slate-500">
              Development mode: no password. Production uses SSO (OIDC).
            </p>
          </form>
        )}
      </div>
    </div>
  );
}

export function AuthCallbackPage() {
  const { completeOidcLogin, status } = useAuth();
  const [error, setError] = useState<unknown>(null);
  const ran = useRef(false);

  useEffect(() => {
    if (ran.current || status === "loading") return;
    ran.current = true; // the authorization code is single-use
    completeOidcLogin().catch(setError);
  }, [status, completeOidcLogin]);

  if (status === "authenticated") return <Navigate to="/workflows" replace />;
  return <div className="p-6">{error ? <ErrorAlert error={error} /> : "Completing sign-in…"}</div>;
}
