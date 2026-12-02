"use client";
import { useEffect, useRef } from "react";
import { useApi } from "@/lib/hooks";
import { chartTimeOptions } from "@/lib/format";
import { Card, PageTitle } from "@/components/ui";
import { useAccountsMap } from "@/components/trading";

function Chart({ kind, data, color = "#2f8cff", height = 240 }: { kind: "line" | "histogram"; data: { time: any; value: number }[]; color?: string; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let chart: any;
    let gone = false;
    import("lightweight-charts").then(({ createChart, ColorType }) => {
      if (gone || !ref.current) return;
      const tz = chartTimeOptions();
      chart = createChart(ref.current, { localization: tz.localization, height, autoSize: true, layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#94a0b8" },
        grid: { vertLines: { color: "#1d2840" }, horzLines: { color: "#1d2840" } }, timeScale: { timeVisible: true, borderColor: "#1d2840" } });
      const s = kind === "line" ? chart.addLineSeries({ color, lineWidth: 2 }) : chart.addHistogramSeries({ color });
      s.setData(data.map((d) => kind === "histogram" ? { ...d, color: d.value >= 0 ? "#16c784" : "#ea3943" } : d));
      chart.timeScale().fitContent();
    });
    return () => { gone = true; chart?.remove(); };
  }, [kind, data, color, height]);
  return data.length ? <div ref={ref} style={{ height }} /> : <p className="py-10 text-center text-sm text-ink-faint">No data in range yet.</p>;
}

const ts = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);
const uniq = (arr: { time: number; value: number }[]) => Array.from(new Map(arr.map((x) => [x.time, x])).values()).sort((a, b) => a.time - b.time);

export default function AnalyticsPage() {
  const { data: m } = useApi<any>("/api/reports/summary?period=monthly", 30000);
  const { data: eq } = useApi<any[]>("/api/reports/equity?hours=168", 60000);
  const acct = useAccountsMap();
  const daily = (m?.daily_pnl ?? []).map((d: any) => ({ time: d.date, value: Number(d.pnl) }));
  let run = 0, peak = 0;
  const equityCurve = daily.map((d: any) => { run += d.value; return { time: d.time, value: run }; });
  const drawdown = equityCurve.map((d: any) => { peak = Math.max(peak, d.value); return { time: d.time, value: d.value - peak }; });
  const byAcct: Record<string, { time: number; value: number }[]> = {};
  const combined: Record<number, number> = {};
  for (const r of eq ?? []) {
    const t = ts(r.ts);
    (byAcct[r.account_id] ??= []).push({ time: t, value: Number(r.equity) });
    combined[t] = (combined[t] ?? 0) + Number(r.equity);
  }
  const latency = (m?.latency_series ?? []).map((x: any, i: number) => ({ time: 1_700_000_000 + i * 60, value: Number(x.diff_ms) }));
  return (
    <div className="space-y-4">
      <PageTitle title="Performance Analytics" sub="Last 30 days of closed trade groups and 7 days of equity snapshots." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Daily profit & loss"><Chart kind="histogram" data={daily} /></Card>
        <Card title="Cumulative realized P&L (combined)"><Chart kind="line" data={equityCurve} /></Card>
        <Card title="Combined equity curve"><Chart kind="line" data={uniq(Object.entries(combined).map(([t, v]) => ({ time: Number(t), value: v })))} color="#16c784" /></Card>
        <Card title="Drawdown"><Chart kind="line" data={drawdown} color="#ea3943" /></Card>
        {Object.entries(byAcct).map(([id, d]) => <Card key={id} title={`Equity — ${acct(Number(id))}`}><Chart kind="line" data={uniq(d)} height={180} /></Card>)}
        <Card title="Account-wise net P&L (30 days)">
          <div className="space-y-2">{(m?.account_pnl ?? []).map((a: any) => {
            const max = Math.max(...m.account_pnl.map((x: any) => Math.abs(Number(x.pnl))), 1);
            return <div key={a.account_id} className="flex items-center gap-3 text-sm"><span className="w-40 truncate">{acct(a.account_id)}</span>
              <div className="h-3 flex-1 rounded bg-bg"><div className={`h-3 rounded ${Number(a.pnl) >= 0 ? "bg-buy" : "bg-sell"}`} style={{ width: `${(Math.abs(Number(a.pnl)) / max) * 100}%` }} /></div>
              <span className="w-24 text-right font-mono">{Number(a.pnl).toFixed(2)}</span></div>;
          })}</div>
        </Card>
        <Card title="Execution time difference per group (ms)"><Chart kind="line" data={latency} color="#f5a524" /></Card>
      </div>
    </div>
  );
}
