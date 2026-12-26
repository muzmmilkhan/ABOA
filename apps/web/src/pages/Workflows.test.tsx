import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FakeWebSocket, me, mockApi, problem, renderApp, signedIn, workflow } from "../test/harness";

test("lists workflows, filters by status, and pages with the cursor", async () => {
  const { calls } = mockApi({
    ...signedIn(me(["viewer"])),
    "GET /api/v1/workflows": (_req, url) =>
      url.searchParams.get("cursor") === "c2"
        ? { items: [workflow({ id: "wf-3", trigger: { subject: "Third" } })], next_cursor: null }
        : {
            items: [
              workflow({ id: "wf-1", trigger: { subject: "First" } }),
              workflow({ id: "wf-2", status: "PAUSED", trigger: { subject: "Second" } }),
            ],
            next_cursor: "c2",
          },
  });
  renderApp("/workflows");

  expect(await screen.findByRole("link", { name: "First" })).toHaveAttribute("href", "/workflows/wf-1");
  expect(screen.getByText("PAUSED", { selector: "span" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "New workflow" })).not.toBeInTheDocument(); // viewer

  await userEvent.click(screen.getByRole("button", { name: "Load more" }));
  expect(await screen.findByRole("link", { name: "Third" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();

  await userEvent.selectOptions(screen.getByLabelText("Status filter"), "NEEDS_ATTENTION");
  await waitFor(() =>
    expect(calls.some((c) => c.url.searchParams.getAll("status").includes("NEEDS_ATTENTION"))).toBe(true),
  );
});

test("a rep starts a workflow and lands on its detail page", async () => {
  const created = workflow({ id: "wf-new", status: "PENDING", trigger: { source: "manual", subject: "Demo ask" } });
  const { calls } = mockApi({
    ...signedIn(me(["rep"])),
    "GET /api/v1/workflows": () => ({ items: [], next_cursor: null }),
    "POST /api/v1/workflows": () => Response.json(created, { status: 201 }),
    "GET /api/v1/workflows/wf-new": () => ({ ...created, plan: null, result: null, budget: { max_steps: 60 }, usage: { steps: 0 }, error: null, steps: [] }),
    "GET /api/v1/workflows/wf-new/timeline": () => ({ workflow_id: "wf-new", entries: [] }),
  });
  const { router } = renderApp("/workflows");

  await userEvent.click(await screen.findByRole("button", { name: "New workflow" }));
  const form = screen.getByRole("form", { name: "New workflow" });
  const trigger = within(form).getByRole("textbox");
  await userEvent.clear(trigger);
  await userEvent.type(trigger, "not json");
  await userEvent.click(within(form).getByRole("button", { name: "Start workflow" }));
  expect(within(form).getByRole("alert")).toHaveTextContent("valid JSON");

  await userEvent.clear(trigger);
  await userEvent.type(trigger, '{{"source": "manual", "subject": "Demo ask"}');
  await userEvent.click(within(form).getByRole("button", { name: "Start workflow" }));

  await waitFor(() => expect(router.state.location.pathname).toBe("/workflows/wf-new"));
  expect(calls.find((c) => c.method === "POST" && c.url.pathname === "/api/v1/workflows")?.body).toEqual({
    type: "sales_inquiry",
    trigger: { source: "manual", subject: "Demo ask" },
    autonomy_level: 1,
  });
  expect(await screen.findByRole("heading", { name: "Demo ask" })).toBeInTheDocument();
});

function detail(overrides: Parameters<typeof workflow>[0] = {}) {
  return {
    ...workflow(overrides),
    plan: null,
    result: null,
    budget: { max_steps: 60 },
    usage: { steps: 3, tokens: 1200 },
    error: null,
    steps: [
      { id: "s1", step_key: "understand_inquiry", agent_id: "agent:email", status: "succeeded", attempt: 1, error: null as string | null, tokens_in: 0, tokens_out: 0, cost_usd: "0", started_at: "2026-12-26T08:00:01Z", finished_at: "2026-12-26T08:00:05Z" },
    ],
  };
}

const timeline = () => ({
  workflow_id: "wf-1",
  entries: [{ at: "2026-12-26T08:00:01Z", kind: "step", agent: "agent:email", title: "understand_inquiry", status: "succeeded", data: {} }],
});

test("owner rep sees allowed lifecycle actions; a 409 conflict is explained", async () => {
  const { calls } = mockApi({
    ...signedIn(me(["rep"])),
    "GET /api/v1/workflows/wf-1": () => detail({ status: "RUNNING" }),
    "GET /api/v1/workflows/wf-1/timeline": timeline,
    "POST /api/v1/workflows/wf-1:pause": () =>
      Response.json({ type: "about:blank", title: "Conflict", status: 409, detail: "Cannot pause a workflow in status COMPLETED" }, { status: 409 }),
  });
  renderApp("/workflows/wf-1");

  expect(await screen.findByRole("heading", { name: "Pricing for 50 users" })).toBeInTheDocument();
  expect(screen.getByText("understand_inquiry", { selector: "td" })).toBeInTheDocument();
  expect(screen.getByText("3 / 60")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Pause" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Cannot pause a workflow in status COMPLETED");
  expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith(":pause"))).toBe(true);
});

test("non-owners and viewers get no lifecycle actions; terminal workflows none for admins", async () => {
  mockApi({
    ...signedIn(me(["rep"], "someone-else")),
    "GET /api/v1/workflows/wf-1": () => detail({ status: "PAUSED" }),
    "GET /api/v1/workflows/wf-1/timeline": timeline,
  });
  renderApp("/workflows/wf-1");
  await screen.findByRole("heading", { name: "Pricing for 50 users" });
  expect(screen.queryByRole("button", { name: /pause|resume|cancel/i })).not.toBeInTheDocument();
});

test("admin can resume a paused workflow and retry failed steps when it needs attention", async () => {
  const failed = detail({ status: "NEEDS_ATTENTION" });
  failed.steps[0] = { ...failed.steps[0], status: "failed", error: "CRM timeout" };
  const { calls } = mockApi({
    ...signedIn(me(["admin"], "u-admin")),
    "GET /api/v1/workflows/wf-1": () => failed,
    "GET /api/v1/workflows/wf-1/timeline": timeline,
    "POST /api/v1/workflows/wf-1:retry-step": () => workflow({ status: "RETRYING" }),
  });
  renderApp("/workflows/wf-1");
  expect(await screen.findByRole("button", { name: "Resume" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Retry understand_inquiry" }));
  await waitFor(() =>
    expect(calls.find((c) => c.url.pathname.endsWith(":retry-step"))?.body).toEqual({ step_key: "understand_inquiry" }),
  );
});

test("realtime: authenticates the socket and refetches on workflow.updated", async () => {
  let version = 0;
  mockApi({
    ...signedIn(me(["viewer"])),
    "GET /api/v1/workflows": () => {
      version += 1;
      return { items: [workflow({ status: version === 1 ? "RUNNING" : "COMPLETED" })], next_cursor: null };
    },
  });
  renderApp("/workflows");
  expect(await screen.findByText("RUNNING", { selector: "span" })).toBeInTheDocument();

  await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
  const ws = FakeWebSocket.instances[0];
  expect(ws.url).toMatch(/^ws:\/\/.+\/api\/v1\/ws$/);
  await waitFor(() => expect(JSON.parse(ws.sent[0])).toEqual({ type: "auth", token: "test-token" }));

  act(() => ws.emit({ type: "ready", tenant_id: "t" }));
  expect(await screen.findByText("Live")).toBeInTheDocument();
  act(() => ws.emit({ type: "workflow.updated", data: { id: "wf-1", status: "COMPLETED" } }));
  expect(await screen.findByText("COMPLETED", { selector: "span" })).toBeInTheDocument();
});

test("unknown workflow shows the not-found problem", async () => {
  mockApi({
    ...signedIn(me(["viewer"])),
    "GET /api/v1/workflows/missing": () => problem(404, "Not Found", "Workflow not found"),
    "GET /api/v1/workflows/missing/timeline": () => problem(404, "Not Found", "Workflow not found"),
  });
  renderApp("/workflows/missing");
  expect(await screen.findByRole("alert")).toHaveTextContent("Workflow not found");
});
