import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { api, unwrap } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Button, ErrorAlert, PageHeader, StatusBadge, formatTime } from "../components/ui";
import { allowedActions, canRetrySteps, subjectOf, type Action } from "./workflowRules";

const LABEL: Record<Action, string> = { pause: "Pause", resume: "Resume", cancel: "Cancel" };

export function WorkflowDetailPage() {
  const { id = "" } = useParams();
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const path = { params: { path: { workflow_id: id } } };

  const workflow = useQuery({
    queryKey: ["workflow", id],
    queryFn: () => unwrap(api.GET("/api/v1/workflows/{workflow_id}", path)),
  });
  const timeline = useQuery({
    queryKey: ["workflow", id, "timeline"],
    queryFn: () => unwrap(api.GET("/api/v1/workflows/{workflow_id}/timeline", path)),
  });

  const act = useMutation({
    mutationFn: async (action: Action | { retry: string }) => {
      if (typeof action === "object") {
        return unwrap(
          api.POST("/api/v1/workflows/{workflow_id}:retry-step", { ...path, body: { step_key: action.retry } }),
        );
      }
      const route = {
        pause: "/api/v1/workflows/{workflow_id}:pause",
        resume: "/api/v1/workflows/{workflow_id}:resume",
        cancel: "/api/v1/workflows/{workflow_id}:cancel",
      } as const;
      return unwrap(api.POST(route[action], path));
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["workflow", id] }),
  });

  if (workflow.isLoading) return <p>Loading…</p>;
  if (workflow.error || !workflow.data || !me) return <ErrorAlert error={workflow.error} />;
  const wf = workflow.data;
  const failedSteps = wf.steps.filter((s) => s.status === "failed");

  return (
    <div className="space-y-6">
      <div className="text-sm">
        <Link to="/workflows" className="text-blue-700 underline">
          ← Workflows
        </Link>
      </div>
      <PageHeader
        title={subjectOf(wf)}
        actions={allowedActions(wf, me).map((a) => (
          <Button
            key={a}
            variant={a === "cancel" ? "danger" : "secondary"}
            disabled={act.isPending}
            onClick={() => act.mutate(a)}
          >
            {LABEL[a]}
          </Button>
        ))}
      />
      <ErrorAlert error={act.error} />

      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 rounded bg-white p-4 text-sm shadow-sm md:grid-cols-4">
        <div>
          <dt className="text-slate-500">Status</dt>
          <dd>
            <StatusBadge status={wf.status} />
          </dd>
        </div>
        <div>
          <dt className="text-slate-500">Type</dt>
          <dd>{wf.type}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Autonomy</dt>
          <dd>L{wf.autonomy_level}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Created</dt>
          <dd>{formatTime(wf.created_at)}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Steps used</dt>
          <dd>
            {String(wf.usage.steps ?? 0)} / {String(wf.budget.max_steps ?? "-")}
          </dd>
        </div>
        <div>
          <dt className="text-slate-500">Tokens</dt>
          <dd>{String(wf.usage.tokens ?? 0)}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Completed</dt>
          <dd>{formatTime(wf.completed_at)}</dd>
        </div>
        {wf.error && (
          <div className="col-span-full text-red-700">
            <dt className="text-slate-500">Error</dt>
            <dd>{wf.error}</dd>
          </div>
        )}
      </dl>

      <section>
        <h2 className="mb-2 font-semibold">Steps</h2>
        <table className="w-full rounded bg-white text-left text-sm shadow-sm">
          <thead className="border-b border-slate-200 text-slate-500">
            <tr>
              <th className="px-3 py-2">Step</th>
              <th className="px-3 py-2">Agent</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Attempt</th>
              <th className="px-3 py-2">Started</th>
              <th className="px-3 py-2">Finished</th>
            </tr>
          </thead>
          <tbody>
            {wf.steps.map((s) => (
              <tr key={s.id} className="border-b border-slate-100">
                <td className="px-3 py-2 font-mono text-xs">{s.step_key}</td>
                <td className="px-3 py-2">{s.agent_id}</td>
                <td className="px-3 py-2">{s.status}</td>
                <td className="px-3 py-2">{s.attempt}</td>
                <td className="px-3 py-2">{formatTime(s.started_at)}</td>
                <td className="px-3 py-2">{formatTime(s.finished_at)}</td>
              </tr>
            ))}
            {wf.steps.length === 0 && (
              <tr>
                <td colSpan={6} className="px-3 py-4 text-center text-slate-500">
                  No steps yet. The agent runtime picks this workflow up from Phase 2.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {canRetrySteps(wf, me) && failedSteps.length > 0 && (
          <div className="mt-3 flex gap-2">
            {failedSteps.map((s) => (
              <Button key={s.id} variant="secondary" onClick={() => act.mutate({ retry: s.step_key })}>
                Retry {s.step_key}
              </Button>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 font-semibold">Timeline</h2>
        <ErrorAlert error={timeline.error} />
        <ol className="space-y-2 text-sm">
          {timeline.data?.entries.map((e, i) => (
            <li key={i} className="rounded bg-white px-3 py-2 shadow-sm">
              <span className="mr-2 text-slate-500">{formatTime(e.at)}</span>
              <span className="mr-2 rounded bg-slate-100 px-1.5 text-xs uppercase">{e.kind.replace("_", " ")}</span>
              <span className="mr-2 font-medium">{e.agent}</span>
              {e.title}
              {e.status && <span className="ml-2 text-slate-500">({e.status})</span>}
            </li>
          ))}
          {timeline.data && timeline.data.entries.length === 0 && (
            <li className="text-slate-500">No activity yet.</li>
          )}
        </ol>
      </section>

      <section>
        <h2 className="mb-2 font-semibold">Trigger</h2>
        <pre className="overflow-auto rounded bg-white p-3 text-xs shadow-sm">{JSON.stringify(wf.trigger, null, 2)}</pre>
      </section>
    </div>
  );
}
