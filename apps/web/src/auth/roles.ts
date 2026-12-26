// Mirrors aboa_api.auth.rbac: business roles are ranked; admin implies every role.
export type Role =
  | "viewer"
  | "rep"
  | "approver"
  | "admin"
  | "platform_engineer"
  | "security_auditor";

const RANK: Partial<Record<Role, number>> = { viewer: 0, rep: 1, approver: 2, admin: 3 };

export function hasRole(roles: readonly string[], role: Role): boolean {
  if (roles.includes(role) || roles.includes("admin")) return true;
  const needed = RANK[role];
  if (needed === undefined) return false;
  return roles.some((r) => (RANK[r as Role] ?? -1) >= needed);
}
