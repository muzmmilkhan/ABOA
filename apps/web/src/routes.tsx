import { Navigate, type RouteObject } from "react-router";
import { useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { DashboardPage } from "./pages/DashboardPage";
import { AuthCallbackPage, LoginPage } from "./pages/LoginPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { WorkflowDetailPage } from "./pages/WorkflowDetailPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";

function RequireAuth() {
  const { status } = useAuth();
  if (status === "loading") return <div className="p-6 text-sm text-slate-500">Loading…</div>;
  if (status === "anonymous") return <Navigate to="/login" replace />;
  return <Layout />;
}

export const routes: RouteObject[] = [
  { path: "/login", element: <LoginPage /> },
  { path: "/auth/callback", element: <AuthCallbackPage /> },
  {
    element: <RequireAuth />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "workflows", element: <WorkflowsPage /> },
      { path: "workflows/:id", element: <WorkflowDetailPage /> },
      { path: "approvals", element: <PlaceholderPage title="Approvals" phase="Phase 3" /> },
      { path: "customers", element: <PlaceholderPage title="Customers" phase="Phase 4" /> },
      { path: "knowledge", element: <PlaceholderPage title="Knowledge Base" phase="Phase 3" /> },
      { path: "agents", element: <PlaceholderPage title="Agents & Permissions" phase="Phase 4" /> },
      { path: "integrations", element: <PlaceholderPage title="Integrations" phase="Phase 4" /> },
      { path: "audit", element: <PlaceholderPage title="Audit Log" phase="Phase 4" /> },
      { path: "reports", element: <PlaceholderPage title="Reports" phase="Phase 4" /> },
      { path: "deployments", element: <PlaceholderPage title="Deployments" phase="Phase 7" /> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
];
