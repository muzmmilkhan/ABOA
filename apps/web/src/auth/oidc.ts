import { UserManager, WebStorageStateStore } from "oidc-client-ts";
import type { AuthConfig } from "../api/client";

let manager: UserManager | null = null;

/** Authorization Code + PKCE against the configured IdP (HLD section 7.1). */
export function oidcManager(config: AuthConfig): UserManager {
  if (!config.issuer || !config.client_id) throw new Error("OIDC is not configured");
  manager ??= new UserManager({
    authority: config.issuer,
    client_id: config.client_id,
    redirect_uri: `${window.location.origin}/auth/callback`,
    post_logout_redirect_uri: `${window.location.origin}/login`,
    response_type: "code",
    scope: config.scopes ?? "openid profile email",
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  return manager;
}
