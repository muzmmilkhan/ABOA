import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, unwrap, type WorkflowStatus } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { hasRole } from "../auth/roles";
import { Button, ErrorAlert, PageHeader, StatusBadge, formatTime } from "../components/ui";
import { subjectOf } from "./workflowRules";

const STATUSES: WorkflowStatus[] = [
  "PENDING",
  "RUNNING",
  "WAITING_APPROVAL",
  "WAITING_EVENT",
  "RETRYING",
  "PAUSED",
  "NEEDS_ATTENTION",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
];
const TYPES = ["sales_inquiry", "deployment_review", "demo_inquiry"] as const;
const PAGE_SIZE = 25;

export function WorkflowsPage() {
  const { me } = useAuth();
  const [status, setStatus] = useState<WorkflowStatus | "">("");
  const [type, setType] = useState<string>("");
  const [creating, setCreating] = useState(false);

  const query = useInfiniteQuery({
    queryKey: ["workflows", { status, type }],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/workflows", {
          params: {
            query: {
              status: status ? [status] : undefined,
              type: type || undefined,
              limit: PAGE_SIZE,
              cursor: pageParam,
            },
          },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const rows = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div>
      <PageHeader
        title="Workflows"
        actions={
          me && hasRole(me.roles, "rep") ? (
            <Button onClick={() => setCreating((v) => !v)}>{creating ? "Close" : "New workflow"}</Button>
          ) : null
        }
      />
      {creating && <NewWorkflowForm onDone={() => setCreating(false)} />}

      <div className="mb-4 flex gap-3 text-sm">
        <label>
          Status{" "}
          <select
            aria-label="Status filter"
            className="rounded border border-slate-300 px-2 py-1"
            value={status}
            onChange={(e) => setStatus(e.target.value as WorkflowStatus | "")}
          >
            <option value="">All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label>
          Type{" "}
          <select
            aria-label="Type filter"
            className="rounded border border-slate-300 px-2 py-1"
            value={type}
            onChange={(e) => setType(e.target.value)}
          >
            <option value="">All</option>
            {TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
      </div>

      <ErrorAlert error={query.error} />
      <table className="w-full border-collapse rounded bg-white text-left text-sm shadow-sm">
        <thead className="border-b border-slate-200 text-slate-500">
          <tr>
            <th className="px-3 py-2">Created</th>
            <th className="px-3 py-2">Type</th>
            <th className="px-3 py-2">Subject</th>
            <th className="px-3 py-2">Status</th>
            <th className="px-3 py-2">Autonomy</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((wf) => (
            <tr key={wf.id} className="border-b border-slate-100 hover:bg-slate-50">
              <td className="px-3 py-2">{formatTime(wf.created_at)}</td>
              <td className="px-3 py-2">{wf.type}</td>
              <td className="px-3 py-2">
                <Link className="text-blue-700 underline" to={`/workflows/${wf.id}`}>
                  {subjectOf(wf)}
                </Link>
              </td>
              <td className="px-3 py-2">
                <StatusBadge status={wf.status} />
              </td>
              <td className="px-3 py-2">L{wf.autonomy_level}</td>
            </tr>
          ))}
          {!query.isLoading && rows.length === 0 && (
            <tr>
              <td colSpan={5} className="px-3 py-6 text-center text-slate-500">
                No workflows match these filters.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {query.hasNextPage && (
        <div className="mt-4">
          <Button variant="secondary" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            {query.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </div>
  );
}

function NewWorkflowForm({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [type, setType] = useState<(typeof TYPES)[number]>("sales_inquiry");
  const [autonomy, setAutonomy] = useState(1);
  const [trigger, setTrigger] = useState('{\n  "source": "manual",\n  "subject": ""\n}');
  const [jsonError, setJsonError] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: (body: { type: (typeof TYPES)[number]; trigger: Record<string, unknown>; autonomy_level: number }) =>
      unwrap(api.POST("/api/v1/workflows", { body })),
    onSuccess: (wf) => {
      void queryClient.invalidateQueries({ queryKey: ["workflows"] });
      onDone();
      void navigate(`/workflows/${wf.id}`);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    let parsed: unknown;
    try {
      parsed = JSON.parse(trigger);
    } catch {
      setJsonError("Trigger must be valid JSON");
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setJsonError("Trigger must be a JSON object");
      return;
    }
    setJsonError(null);
    create.mutate({ type, trigger: parsed as Record<string, unknown>, autonomy_level: autonomy });
  };

  return (
    <form onSubmit={submit} aria-label="New workflow" className="mb-6 space-y-3 rounded border border-slate-200 bg-white p-4 text-sm">
      <div className="flex gap-4">
        <label>
          Type{" "}
          <select className="rounded border border-slate-300 px-2 py-1" value={type} onChange={(e) => setType(e.target.value as (typeof TYPES)[number])}>
            {TYPES.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </label>
        <label>
          Autonomy{" "}
          <select className="rounded border border-slate-300 px-2 py-1" value={autonomy} onChange={(e) => setAutonomy(Number(e.target.value))}>
            {[0, 1, 2, 3].map((l) => (
              <option key={l} value={l}>
                L{l}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label className="block">
        Trigger (JSON)
        <textarea className="mt-1 block h-28 w-full rounded border border-slate-300 p-2 font-mono text-xs" value={trigger} onChange={(e) => setTrigger(e.target.value)} />
      </label>
      {jsonError && <div role="alert" className="text-red-700">{jsonError}</div>}
      <ErrorAlert error={create.error} />
      <Button type="submit" disabled={create.isPending}>
        Start workflow
      </Button>
    </form>
  );
}
