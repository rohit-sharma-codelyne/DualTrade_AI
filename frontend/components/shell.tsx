"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import {
  Activity, AlertOctagon, BarChart3, Bell, BookCopy, FileClock, Gauge, History, Layers, LayoutDashboard,
  ListTree, LogOut, Menu, Server, Settings, Shield, Users, Wallet, Zap,
} from "lucide-react";
import { api, getToken, setToken } from "@/lib/api";
import { cn, setDisplayTimezone } from "@/lib/format";
import { LiveProvider, useLive } from "@/lib/live";
import { useMe } from "@/lib/hooks";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/trade", label: "Quick Trade", icon: Zap },
  { href: "/trade/advanced", label: "Multi-Account", icon: Layers },
  { href: "/positions", label: "Live Positions", icon: Activity },
  { href: "/groups", label: "Trade Groups", icon: ListTree },
  { href: "/accounts", label: "MT5 Accounts", icon: Wallet },
  { href: "/templates", label: "Templates", icon: BookCopy },
  { href: "/risk", label: "Risk Management", icon: Shield },
  { href: "/emergency", label: "Emergency Control", icon: AlertOctagon },
  { href: "/history", label: "Trade History", icon: History },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/notifications", label: "Notifications", icon: Bell },
  { href: "/logs", label: "Execution Logs", icon: FileClock },
  { href: "/health", label: "System Health", icon: Server },
  { href: "/users", label: "Users", icon: Users },
  { href: "/settings", label: "Settings", icon: Settings },
];

function ModeBanner() {
  const { state, connected } = useLive();
  if (!state) return null;
  const live = state.mode === "live";
  return (
    <div className={cn("flex flex-wrap items-center gap-3 px-4 py-1.5 text-xs font-semibold",
      live ? "bg-sell text-white" : "bg-accent-soft text-accent")}>
      <span>{live ? "● LIVE MODE — REAL MONEY" : "● DEMO MODE — no real transactions"}</span>
      {!state.can_trade && <span className="rounded bg-warn px-2 py-0.5 text-black">New orders blocked: {state.block_reason}</span>}
      {!connected && <span className="rounded bg-warn px-2 py-0.5 text-black">Live feed reconnecting…</span>}
    </div>
  );
}

function Inner({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const { data: me } = useMe();

  useEffect(() => {
    api("/api/settings").then((s) => setDisplayTimezone(s.display_timezone)).catch(() => {});
  }, []);

  const logout = async () => {
    try { await api("/api/auth/logout", { method: "POST" }); } catch {}
    setToken(null);
    router.push("/login");
  };

  return (
    <div className="flex min-h-screen">
      <aside className={cn("fixed inset-y-0 left-0 z-40 w-60 border-r border-bg-line bg-bg-panel transition-transform lg:static lg:translate-x-0",
        open ? "translate-x-0" : "-translate-x-full")}>
        <div className="flex h-14 items-center gap-2 border-b border-bg-line px-4">
          <Gauge className="h-5 w-5 text-accent" />
          <span className="font-semibold tracking-wide">DualTrade <span className="text-accent">AI</span></span>
        </div>
        <nav className="space-y-0.5 overflow-y-auto p-2" style={{ maxHeight: "calc(100vh - 7.5rem)" }}>
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? pathname === "/" : pathname === href || (pathname.startsWith(href + "/") && href !== "/trade");
            return (
              <Link key={href} href={href} onClick={() => setOpen(false)}
                className={cn("flex items-center gap-3 rounded-md px-3 py-2 text-sm",
                  active ? "bg-accent-soft text-accent" : "text-ink-dim hover:bg-bg-raised hover:text-ink")}>
                <Icon className="h-4 w-4" />{label}
              </Link>
            );
          })}
        </nav>
        <div className="absolute bottom-0 w-full border-t border-bg-line p-3 text-xs text-ink-dim">
          <div className="truncate">{me?.email}</div>
          <div className="flex items-center justify-between">
            <span className="uppercase">{me?.role?.replace("_", " ")}</span>
            <button onClick={logout} className="flex items-center gap-1 hover:text-ink"><LogOut className="h-3 w-3" />Logout</button>
          </div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <ModeBanner />
        <div className="flex h-12 items-center border-b border-bg-line px-4 lg:hidden">
          <button onClick={() => setOpen(!open)} aria-label="Menu"><Menu className="h-5 w-5" /></button>
          <span className="ml-3 font-semibold">DualTrade AI</span>
        </div>
        <main className="flex-1 p-4 lg:p-6">{children}</main>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!getToken()) router.replace("/login");
    else setReady(true);
  }, [router]);
  if (!ready) return null;
  return <LiveProvider><Inner>{children}</Inner></LiveProvider>;
}
