import { hasRole } from "./roles";

test.each([
  [["viewer"], "viewer", true],
  [["viewer"], "rep", false],
  [["approver"], "rep", true],
  [["rep"], "approver", false],
  [["admin"], "security_auditor", true],
  [["approver"], "platform_engineer", false],
  [["platform_engineer"], "rep", false],
  [[], "viewer", false],
] as const)("%j has %s -> %s", (roles, role, expected) => {
  expect(hasRole(roles, role)).toBe(expected);
});
