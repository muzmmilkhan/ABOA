import { NavLink, Outlet } from "react-router";
import { useAuth } from "../auth/AuthContext";
import { useRealtime } from "../realtime/useRealtime";

export const NAV = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/workflows", label: "Workflows" },
  { to: "/approvals", label: "Approvals" },
  { to: "/customers", label: "Customers" },
  { to: "/knowledge", label: "Knowledge Base" },
  { to: "/agents", label: "Agents & Permissions" },
  { to: "/integrations", label: "Integrations" },
  { to: "/audit", label: "Audit Log" },
  { to: "/reports", label: "Reports" },
  { to: "/deployments", label: "Deployments" },
] as const;

export function Layout() {
  const { me, token, logout } = useAuth();
  const live = useRealtime(token);

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <nav aria-label="Main" className="w-56 shrink-0 border-r border-slate-200 bg-white p-4">
        <div className="mb-6 text-lg font-bold">ABOA</div>
        <ul className="space-y-1 text-sm">
          {NAV.map((item) => (
            <li key={item.to}>
              <NavLink
                to={item.to}
                end={"end" in item}
                className={({ isActive }) =>
                  `block rounded px-2 py-1.5 ${isActive ? "bg-slate-900 text-white" : "hover:bg-slate-100"}`
                }
              >
                {item.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <div className="flex flex-1 flex-col">
        <header className="flex items-center justify-end gap-4 border-b border-slate-200 bg-white px-6 py-3 text-sm">
          <span className="flex items-center gap-1.5" title={live ? "Live updates connected" : "Live updates disconnected"}>
            <span className={`h-2 w-2 rounded-full ${live ? "bg-green-500" : "bg-slate-300"}`} />
            {live ? "Live" : "Offline"}
          </span>
          <span>
            {me?.display_name ?? me?.email}{" "}
            <span className="text-slate-500">({me?.roles.join(", ")})</span>
          </span>
          <button type="button" className="text-slate-600 underline" onClick={() => void logout()}>
            Sign out
          </button>
        </header>
        <main className="flex-1 p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
