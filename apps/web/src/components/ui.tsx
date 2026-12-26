import type { ReactNode } from "react";
import { ApiError, type WorkflowStatus } from "../api/client";

const STATUS_STYLE: Record<WorkflowStatus, string> = {
  PENDING: "bg-slate-100 text-slate-700",
  RUNNING: "bg-blue-100 text-blue-800",
  WAITING_APPROVAL: "bg-amber-100 text-amber-800",
  WAITING_EVENT: "bg-indigo-100 text-indigo-800",
  RETRYING: "bg-orange-100 text-orange-800",
  PAUSED: "bg-slate-200 text-slate-800",
  NEEDS_ATTENTION: "bg-red-100 text-red-800",
  COMPLETED: "bg-green-100 text-green-800",
  FAILED: "bg-red-200 text-red-900",
  CANCELLED: "bg-slate-100 text-slate-500",
};

export function StatusBadge({ status }: { status: WorkflowStatus }) {
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[status]}`}>
      {status.replaceAll("_", " ")}
    </span>
  );
}

export function ErrorAlert({ error }: { error: unknown }) {
  if (!error) return null;
  const message =
    error instanceof ApiError
      ? `${error.problem.title}${error.problem.detail ? `: ${error.problem.detail}` : ""}`
      : "Something went wrong. Please try again.";
  return (
    <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
      {message}
    </div>
  );
}

export function Button({
  children,
  variant = "primary",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" }) {
  const styles = {
    primary: "bg-slate-900 text-white hover:bg-slate-700",
    secondary: "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50",
    danger: "bg-red-600 text-white hover:bg-red-500",
  }[variant];
  return (
    <button
      type="button"
      {...props}
      className={`rounded px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${styles} ${props.className ?? ""}`}
    >
      {children}
    </button>
  );
}

export function PageHeader({ title, actions }: { title: string; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex items-center justify-between">
      <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
      <div className="flex gap-2">{actions}</div>
    </div>
  );
}

export function formatTime(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString() : "-";
}
