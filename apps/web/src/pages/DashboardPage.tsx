import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, unwrap } from "../api/client";
import { ErrorAlert, PageHeader, StatusBadge, formatTime } from "../components/ui";
import { subjectOf } from "./workflowRules";

export function DashboardPage() {
  const recent = useQuery({
    queryKey: ["workflows", { recent: true }],
    queryFn: () => unwrap(api.GET("/api/v1/workflows", { params: { query: { limit: 5 } } })),
  });
  return (
    <div>
      <PageHeader title="Dashboard" />
      <p className="mb-6 text-sm text-slate-600">Live KPIs (SLA, approvals, cost) arrive in Phase 4.</p>
      <h2 className="mb-2 font-semibold">Recent workflows</h2>
      <ErrorAlert error={recent.error} />
      <ul className="space-y-2 text-sm">
        {recent.data?.items.map((wf) => (
          <li key={wf.id} className="flex items-center gap-3 rounded bg-white px-3 py-2 shadow-sm">
            <StatusBadge status={wf.status} />
            <Link className="text-blue-700 underline" to={`/workflows/${wf.id}`}>
              {subjectOf(wf)}
            </Link>
            <span className="text-slate-500">{formatTime(wf.created_at)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
