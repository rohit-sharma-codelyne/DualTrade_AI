"use client";
// Real-time state via WebSocket: account snapshots every second + pushed events.
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { getToken, wsBaseUrl } from "./api";

export type AccountLive = {
  account_id: number; status: string; healthy: boolean; error: string | null; latency_ms: number | null;
  last_sync: string | null; balance: string | null; credit: string | null; equity: string | null;
  floating: string | null; margin: string | null; margin_free: string | null; margin_level: string | null;
  leverage: number | null; currency: string | null; open_positions: number; pending_orders: number;
};
export type TradingState = {
  mode: "demo" | "live"; paused: boolean; kill_switch: boolean; blocks: Record<string, string>;
  recovering: boolean; can_trade: boolean; block_reason: string | null;
};
export type LiveEvent = { topic: string; ts?: string; data: any };

type Ctx = {
  connected: boolean;
  accounts: AccountLive[];
  totals: Record<string, any> | null;
  state: TradingState | null;
  events: LiveEvent[];
  pnlSeries: { time: number; value: number }[];
};

const LiveContext = createContext<Ctx>({ connected: false, accounts: [], totals: null, state: null, events: [], pnlSeries: [] });

export function LiveProvider({ children }: { children: ReactNode }) {
  const [ctx, setCtx] = useState<Ctx>({ connected: false, accounts: [], totals: null, state: null, events: [], pnlSeries: [] });
  const retry = useRef(0);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;
    let ping: ReturnType<typeof setInterval>;

    const connect = () => {
      const token = getToken();
      if (!token) return;
      ws = new WebSocket(`${wsBaseUrl()}/ws?token=${encodeURIComponent(token)}`);
      ws.onopen = () => {
        retry.current = 0;
        setCtx((c) => ({ ...c, connected: true }));
        ping = setInterval(() => ws?.readyState === 1 && ws.send("ping"), 15000);
      };
      ws.onmessage = (m) => {
        const msg: LiveEvent = JSON.parse(m.data);
        if (msg.topic === "pong") return;
        setCtx((c) => {
          if (msg.topic === "snapshot") {
            const floating = Number(msg.data.totals?.floating ?? 0);
            const t = Math.floor(Date.now() / 1000);
            const series = [...c.pnlSeries.filter((p) => p.time < t), { time: t, value: floating }].slice(-1800);
            return { ...c, accounts: msg.data.accounts, totals: msg.data.totals, state: msg.data.state, pnlSeries: series };
          }
          if (msg.topic === "trading_state") return { ...c, state: msg.data, events: [msg, ...c.events].slice(0, 200) };
          if (msg.topic === "notification" && typeof window !== "undefined" && "Notification" in window
              && Notification.permission === "granted" && msg.data.severity !== "info") {
            new Notification(msg.data.title, { body: msg.data.body });
          }
          return { ...c, events: [msg, ...c.events].slice(0, 200) };
        });
      };
      ws.onclose = () => {
        clearInterval(ping);
        setCtx((c) => ({ ...c, connected: false }));
        if (!closed) timer = setTimeout(connect, Math.min(15000, 1000 * 2 ** retry.current++));
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      clearInterval(ping);
      ws?.close();
    };
  }, []);

  return <LiveContext.Provider value={ctx}>{children}</LiveContext.Provider>;
}

export const useLive = () => useContext(LiveContext);
