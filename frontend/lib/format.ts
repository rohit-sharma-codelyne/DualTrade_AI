import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export type Num = string | number | null | undefined;

export function num(v: Num): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

export function money(v: Num, digits = 2): string {
  const n = num(v);
  if (n === null) return "—";
  return n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function signed(v: Num, digits = 2): string {
  const n = num(v);
  if (n === null) return "—";
  return (n > 0 ? "+" : "") + money(n, digits);
}

export function pnlClass(v: Num): string {
  const n = num(v);
  if (n === null || n === 0) return "text-ink-dim";
  return n > 0 ? "text-buy" : "text-sell";
}

let displayTz = "Asia/Kolkata";
export function setDisplayTimezone(tz: string) {
  displayTz = tz || "Asia/Kolkata";
}

export const getDisplayTz = () => displayTz;

/** lightweight-charts works in UTC seconds; format axis/crosshair in the configured display timezone. */
export function chartTimeOptions() {
  const fmt = (t: any, opts: Intl.DateTimeFormatOptions) =>
    typeof t === "number" ? new Date(t * 1000).toLocaleString("en-IN", { timeZone: displayTz, hour12: false, ...opts }) : String(t);
  return {
    localization: { timeFormatter: (t: any) => fmt(t, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }) },
    timeScale: { tickMarkFormatter: (t: any) => fmt(t, { hour: "2-digit", minute: "2-digit" }) },
  };
}

export function dt(v: string | null | undefined, withSeconds = true): string {
  if (!v) return "—";
  const d = new Date(v);
  return d.toLocaleString("en-IN", {
    timeZone: displayTz, year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: withSeconds ? "2-digit" : undefined, hour12: false,
  });
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const h = Math.floor(seconds / 3600), m = Math.floor((seconds % 3600) / 60), s = seconds % 60;
  return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
}
