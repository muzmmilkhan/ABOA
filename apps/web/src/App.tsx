// Operations Control Center shell. Screens are built from Phase 1 onward (PRD section 4.6).
const SCREENS = [
  "Dashboard",
  "Workflows",
  "Approvals",
  "Customers",
  "Knowledge Base",
  "Agents & Permissions",
  "Integrations",
  "Audit Log",
  "Reports",
  "Deployments",
] as const;

export function App() {
  return (
    <div style={{ display: "flex", minHeight: "100vh", fontFamily: "system-ui, sans-serif" }}>
      <nav aria-label="Main" style={{ width: 220, padding: 16, borderRight: "1px solid #ddd" }}>
        <strong>ABOA</strong>
        <ul style={{ listStyle: "none", padding: 0 }}>
          {SCREENS.map((s) => (
            <li key={s} style={{ padding: "6px 0" }}>
              {s}
            </li>
          ))}
        </ul>
      </nav>
      <main style={{ padding: 24 }}>
        <h1>Operations Control Center</h1>
        <p>Phase 0 scaffold.</p>
      </main>
    </div>
  );
}
