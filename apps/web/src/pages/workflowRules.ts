import type { Me, WorkflowStatus, WorkflowSummary } from "../api/client";
import { hasRole } from "../auth/roles";

// Mirrors aboa_common.workflow_states.OPERATOR_TRANSITIONS (the API enforces it; the UI only
// hides actions that would be rejected).
const TERMINAL: WorkflowStatus[] = ["COMPLETED", "FAILED", "CANCELLED"];

export type Action = "pause" | "resume" | "cancel";

export function allowedActions(wf: WorkflowSummary, me: Me): Action[] {
  const canOperate =
    hasRole(me.roles, "admin") || (hasRole(me.roles, "rep") && wf.owner_user_id === me.user_id);
  if (!canOperate || TERMINAL.includes(wf.status)) return [];
  const actions: Action[] = [];
  if (wf.status !== "PAUSED") actions.push("pause");
  if (wf.status === "PAUSED" || wf.status === "NEEDS_ATTENTION") actions.push("resume");
  actions.push("cancel");
  return actions;
}

export function canRetrySteps(wf: WorkflowSummary, me: Me): boolean {
  return hasRole(me.roles, "admin") && wf.status === "NEEDS_ATTENTION";
}

export function subjectOf(wf: WorkflowSummary): string {
  const t = wf.trigger as Record<string, unknown>;
  for (const key of ["subject", "title", "message_id", "source"]) {
    if (typeof t[key] === "string" && t[key]) return t[key] as string;
  }
  return "-";
}
