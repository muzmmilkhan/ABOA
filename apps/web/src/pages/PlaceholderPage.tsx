import { PageHeader } from "../components/ui";

export function PlaceholderPage({ title, phase }: { title: string; phase: string }) {
  return (
    <div>
      <PageHeader title={title} />
      <p className="text-sm text-slate-600">This screen arrives in {phase} (see the Phase Plan).</p>
    </div>
  );
}
