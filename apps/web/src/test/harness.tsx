import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { vi } from "vitest";
import type { Me, WorkflowSummary } from "../api/client";
import { makeQueryClient } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { routes } from "../routes";

export type Handler = (req: Request, url: URL) => unknown | Response | Promise<unknown | Response>;

/** Route fetch calls by "METHOD /path" to handlers; unmatched calls fail the test loudly. */
export function mockApi(handlers: Record<string, Handler>) {
  const calls: { method: string; url: URL; body: unknown }[] = [];
  const fetchMock = vi.fn(async (req: Request) => {
    const url = new URL(req.url);
    const key = `${req.method} ${url.pathname}`;
    const body = req.method === "GET" ? undefined : await req.clone().json().catch(() => undefined);
    calls.push({ method: req.method, url, body });
    const handler = handlers[key];
    if (!handler) throw new Error(`Unmocked API call: ${key}`);
    const result = await handler(req, url);
    if (result instanceof Response) return result;
    return Response.json(result);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

export function problem(status: number, title: string, detail?: string): Response {
  return new Response(JSON.stringify({ type: "about:blank", title, status, detail }), {
    status,
    headers: { "Content-Type": "application/problem+json" },
  });
}

export class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
    queueMicrotask(() => this.onopen?.());
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.onclose?.({ code: 1000 });
  }
  emit(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
}

export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const queryClient = makeQueryClient();
  queryClient.setDefaultOptions({ queries: { retry: false, staleTime: 0 } });
  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { router, queryClient };
}

export const TENANT = "00000000-0000-4000-8000-000000000001";

export function me(roles: string[], userId = "u-rep"): Me {
  return { user_id: userId, tenant_id: TENANT, email: `${roles[0]}@aboa.local`, display_name: `Test ${roles[0]}`, roles };
}

export function workflow(overrides: Partial<WorkflowSummary> = {}): WorkflowSummary {
  return {
    id: "wf-1",
    type: "sales_inquiry",
    status: "RUNNING",
    autonomy_level: 1,
    customer_id: null,
    owner_user_id: "u-rep",
    trigger: { source: "email", subject: "Pricing for 50 users" },
    created_at: "2026-12-26T08:00:00Z",
    updated_at: "2026-12-26T08:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

/** Mocks for a signed-in session (token already in sessionStorage). */
export function signedIn(user: Me): Record<string, Handler> {
  sessionStorage.setItem("aboa.devToken", "test-token");
  return {
    "GET /api/v1/auth/config": () => ({ mode: "dev" }),
    "GET /api/v1/auth/me": () => user,
  };
}
