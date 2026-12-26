import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { me, mockApi, problem, renderApp } from "../test/harness";

test("dev login signs in, stores the token, and opens workflows", async () => {
  const user = me(["rep"]);
  const { calls } = mockApi({
    "GET /api/v1/auth/config": () => ({ mode: "dev" }),
    "POST /api/v1/auth/dev-login": () => ({ access_token: "tok-123", token_type: "Bearer", expires_in: 3600 }),
    "GET /api/v1/auth/me": () => user,
    "GET /api/v1/workflows": () => ({ items: [], next_cursor: null }),
  });
  const { router } = renderApp("/workflows");

  await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
  const email = await screen.findByLabelText(/email/i);
  await userEvent.clear(email);
  await userEvent.type(email, "rep@aboa.local");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

  await screen.findByRole("heading", { name: "Workflows" });
  expect(sessionStorage.getItem("aboa.devToken")).toBe("tok-123");
  expect(calls.find((c) => c.method === "POST")?.body).toEqual({ email: "rep@aboa.local" });
  const meCall = vi.mocked(globalThis.fetch).mock.calls.find(([r]) =>
    (r as Request).url.endsWith("/auth/me"),
  );
  expect((meCall?.[0] as Request).headers.get("Authorization")).toBe("Bearer tok-123");
  expect(screen.getByText("Test rep")).toBeInTheDocument();
});

test("shows the API's problem detail when login is refused", async () => {
  mockApi({
    "GET /api/v1/auth/config": () => ({ mode: "dev" }),
    "POST /api/v1/auth/dev-login": () => problem(403, "Forbidden", "No ABOA account is provisioned for this email"),
  });
  renderApp("/login");
  await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("No ABOA account is provisioned");
});

test("an expired session (401) returns to the login page", async () => {
  sessionStorage.setItem("aboa.devToken", "stale");
  mockApi({
    "GET /api/v1/auth/config": () => ({ mode: "dev" }),
    "GET /api/v1/auth/me": () => problem(401, "Unauthorized", "Invalid or expired token"),
  });
  const { router } = renderApp("/workflows");
  await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
  expect(sessionStorage.getItem("aboa.devToken")).toBeNull();
});

test("OIDC mode offers SSO instead of the dev form", async () => {
  mockApi({
    "GET /api/v1/auth/config": () => ({ mode: "oidc", issuer: "https://idp.example.com", client_id: "aboa-web", scopes: "openid" }),
  });
  renderApp("/login");
  expect(await screen.findByRole("button", { name: "Sign in with SSO" })).toBeInTheDocument();
  expect(screen.queryByLabelText(/email/i)).not.toBeInTheDocument();
});
