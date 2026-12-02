"use client";
// shadcn-style primitives (hand-written; same API shape so they can be swapped for generated shadcn/ui).
import { forwardRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from "react";
import { cn } from "@/lib/format";

type Variant = "default" | "buy" | "sell" | "warn" | "ghost" | "outline" | "danger";
const variants: Record<Variant, string> = {
  default: "bg-accent text-white hover:bg-accent/90",
  buy: "bg-buy text-black hover:bg-buy/90",
  sell: "bg-sell text-white hover:bg-sell/90",
  warn: "bg-warn text-black hover:bg-warn/90",
  danger: "bg-sell/90 text-white hover:bg-sell border border-sell",
  ghost: "bg-transparent hover:bg-bg-raised text-ink-dim hover:text-ink",
  outline: "border border-bg-line bg-bg-panel hover:bg-bg-raised text-ink",
};

export const Button = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md" | "lg" }>(
  ({ className, variant = "default", size = "md", ...props }, ref) => (
    <button ref={ref} className={cn(
      "inline-flex items-center justify-center gap-2 rounded-md font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
      size === "sm" ? "h-8 px-3 text-xs" : size === "lg" ? "h-14 px-6 text-base" : "h-10 px-4 text-sm",
      variants[variant], className)} {...props} />
  ),
);
Button.displayName = "Button";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(({ className, ...props }, ref) => (
  <input ref={ref} className={cn("h-10 w-full rounded-md border border-bg-line bg-bg px-3 text-sm text-ink placeholder:text-ink-faint focus:border-accent focus:outline-none", className)} {...props} />
));
Input.displayName = "Input";

export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn("h-10 w-full rounded-md border border-bg-line bg-bg px-3 text-sm text-ink focus:border-accent focus:outline-none", className)} {...props}>{children}</select>;
}

export function Label({ children, className }: { children: ReactNode; className?: string }) {
  return <label className={cn("mb-1 block text-xs font-medium uppercase tracking-wide text-ink-dim", className)}>{children}</label>;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return <div><Label>{label}</Label>{children}{hint && <p className="mt-1 text-xs text-ink-faint">{hint}</p>}</div>;
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn("rounded-lg border border-bg-line bg-bg-panel", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between border-b border-bg-line px-4 py-3">
          <h2 className="text-sm font-semibold text-ink">{title}</h2>
          <div className="flex items-center gap-2">{actions}</div>
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

const badgeTones: Record<string, string> = {
  green: "bg-buy-soft text-buy", red: "bg-sell-soft text-sell", amber: "bg-warn-soft text-warn",
  blue: "bg-accent-soft text-accent", gray: "bg-bg-raised text-ink-dim",
};
export function Badge({ tone = "gray", children }: { tone?: keyof typeof badgeTones; children: ReactNode }) {
  return <span className={cn("inline-flex items-center rounded px-2 py-0.5 text-xs font-medium", badgeTones[tone])}>{children}</span>;
}

export function statusTone(status: string): keyof typeof badgeTones {
  if (["Active", "connected", "filled", "Closed"].includes(status)) return status === "Closed" ? "gray" : "green";
  if (["Failed", "error", "rejected", "disconnected"].includes(status)) return "red";
  if (["Reconciliation Required", "Partially Executed", "unknown", "partial", "Closing"].includes(status)) return "amber";
  return "blue";
}

export function Stat({ label, value, tone, sub }: { label: string; value: ReactNode; tone?: string; sub?: ReactNode }) {
  return (
    <div className="rounded-lg border border-bg-line bg-bg-panel p-4">
      <div className="text-xs uppercase tracking-wide text-ink-dim">{label}</div>
      <div className={cn("mt-1 font-mono text-xl font-semibold text-ink", tone)}>{value}</div>
      {sub && <div className="mt-1 text-xs text-ink-faint">{sub}</div>}
    </div>
  );
}

export function Table({ head, children, empty }: { head: ReactNode[]; children: ReactNode; empty?: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-max text-left text-sm">
        <thead><tr className="border-b border-bg-line text-xs uppercase tracking-wide text-ink-dim">
          {head.map((h, i) => <th key={i} className="whitespace-nowrap px-3 py-2 font-medium">{h}</th>)}
        </tr></thead>
        <tbody className="divide-y divide-bg-line">{children}</tbody>
      </table>
      {empty && <p className="py-8 text-center text-sm text-ink-faint">Nothing to show yet.</p>}
    </div>
  );
}

export function Td({ children, className }: { children: ReactNode; className?: string }) {
  return <td className={cn("whitespace-nowrap px-3 py-2 text-ink", className)}>{children}</td>;
}

export function Modal({ open, title, onClose, children, wide }: { open: boolean; title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/70 p-4 pt-16" onClick={onClose}>
      <div className={cn("w-full rounded-lg border border-bg-line bg-bg-panel shadow-2xl", wide ? "max-w-4xl" : "max-w-lg")} onClick={(e) => e.stopPropagation()}>
        <header className="flex items-center justify-between border-b border-bg-line px-5 py-3">
          <h3 className="font-semibold">{title}</h3>
          <button onClick={onClose} className="text-ink-dim hover:text-ink" aria-label="Close">✕</button>
        </header>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function ErrorBox({ errors }: { errors: string[] | string | null | undefined }) {
  if (!errors || (Array.isArray(errors) && !errors.length)) return null;
  const list = Array.isArray(errors) ? errors : [errors];
  return (
    <div className="rounded-md border border-sell/40 bg-sell-soft px-3 py-2 text-sm text-sell">
      {list.map((e, i) => <div key={i}>{e}</div>)}
    </div>
  );
}

export function Spinner() {
  return <div className="h-5 w-5 animate-spin rounded-full border-2 border-accent border-t-transparent" />;
}

export function PageTitle({ title, sub, actions }: { title: string; sub?: string; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div><h1 className="text-xl font-semibold">{title}</h1>{sub && <p className="text-sm text-ink-dim">{sub}</p>}</div>
      <div className="flex flex-wrap gap-2">{actions}</div>
    </div>
  );
}
