"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { AlertOctagon, Pause, Play, XCircle } from "lucide-react";
import { api, newIdempotencyKey } from "@/lib/api";
import { chartTimeOptions, cn, money, num, pnlClass, signed } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useLive, type AccountLive } from "@/lib/live";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, Select, Stat, statusTone, Table, Td } from "@/components/ui";

export const INSTRUMENTS = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "BTCUSD"];
export const QUICK_LOTS = ["0.01", "0.05", "0.10", "0.20", "0.50", "1.00", "2.00", "5.00"];
export const MODES = [
  { v: "money", l: "Dollar amount ($)" },
  { v: "price_distance", l: "Gold/price distance ($)" },
  { v: "points", l: "MT5 points (× broker point size)" },
  { v: "price", l: "Exact price" },
  { v: "balance_pct", l: "% of balance" },
  { v: "rr", l: "Risk:Reward ratio" },
];

export type Protection = { mode: string; value: string } | null;
export type Account = { id: number; display_name: string; broker_name: string; currency: string; is_live: boolean; lot_multiplier: string; default_lot: string; live?: AccountLive };

export function ProtectionEditor({ label, value, onChange }: { label: string; value: Protection; onChange: (p: Protection) => void }) {
  const enabled = value !== null;
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs font-medium uppercase tracking-wide text-ink-dim">{label}</span>
        <label className="flex items-center gap-1 text-xs text-ink-dim">
          <input type="checkbox" checked={enabled} onChange={(e) => onChange(e.target.checked ? { mode: "money", value: "" } : null)} /> enable
        </label>
      </div>
      <div className="flex gap-2">
        <Select disabled={!enabled} value={value?.mode ?? "money"} onChange={(e) => onChange({ mode: e.target.value, value: value?.value ?? "" })} className="w-1/2">
          {MODES.map((m) => <option key={m.v} value={m.v}>{m.l}</option>)}
        </Select>
        <Input disabled={!enabled} type="number" step="any" min="0" placeholder="value" value={value?.value ?? ""}
          onChange={(e) => onChange({ mode: value?.mode ?? "money", value: e.target.value })} className="w-1/2" />
      </div>
    </div>
  );
}

const clean = (p: Protection) => (p && p.value !== "" && Number(p.value) > 0 ? p : null);

export function QuickTradePanel({ compact = false }: { compact?: boolean }) {
  const { data: accounts } = useApi<Account[]>("/api/accounts", 5000);
  const { data: templates } = useApi<any[]>("/api/templates");
  const { state } = useLive();
  const [a, setA] = useState<number | "">("");
  const [b, setB] = useState<number | "">("");
  const [instrument, setInstrument] = useState("XAUUSD");
  const [lotMode, setLotMode] = useState<"same" | "individual">("same");
  const [lot, setLot] = useState("0.01");
  const [lotA, setLotA] = useState("0.01");
  const [lotB, setLotB] = useState("0.01");
  const [useMult, setUseMult] = useState(false);
  const [tp, setTp] = useState<Protection>({ mode: "money", value: "250" });
  const [sl, setSl] = useState<Protection>({ mode: "money", value: "250" });
  const [perAccount, setPerAccount] = useState(false);
  const [tpA, setTpA] = useState<Protection>(null);
  const [slA, setSlA] = useState<Protection>(null);
  const [tpB, setTpB] = useState<Protection>(null);
  const [slB, setSlB] = useState<Protection>(null);
  const [combinedTarget, setCombinedTarget] = useState("");
  const [combinedLoss, setCombinedLoss] = useState("");
  const [closeRemaining, setCloseRemaining] = useState(true);
  const [policy, setPolicy] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [direction, setDirection] = useState<"A_BUY_B_SELL" | "A_SELL_B_BUY">("A_BUY_B_SELL");
  const [confirmLive, setConfirmLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [result, setResult] = useState<any>(null);
  const keyRef = useRef<string | null>(null);
  const { data: quote } = useApi<any>(a ? `/api/market/quote?account_id=${a}&instrument=${instrument}` : null, 1000);

  useEffect(() => {
    if (accounts && accounts.length >= 2 && a === "" && b === "") { setA(accounts[0].id); setB(accounts[1].id); }
  }, [accounts, a, b]);

  const applyTemplate = (id: string) => {
    const t = templates?.find((x) => String(x.id) === id);
    if (!t) return;
    setInstrument(t.symbol);
    if (t.legs?.[0]?.account_id) setA(t.legs[0].account_id);
    if (t.legs?.[1]?.account_id) setB(t.legs[1].account_id);
    if (t.legs?.[0]?.lot) { setLot(String(t.legs[0].lot)); setLotA(String(t.legs[0].lot)); setLotB(String(t.legs[1]?.lot ?? t.legs[0].lot)); }
    setTp(t.tp ? { mode: t.tp.mode, value: String(t.tp.value) } : null);
    setSl(t.sl ? { mode: t.sl.mode, value: String(t.sl.value) } : null);
    setCombinedTarget(t.combined_target ?? "");
    setCombinedLoss(t.combined_max_loss ?? "");
    setCloseRemaining(t.close_remaining_leg);
  };

  const previewTokenRef = useRef<string | null>(null);

  const body = (withPreviewToken = false) => ({
    account_a: Number(a), account_b: Number(b), instrument, direction,
    ...(lotMode === "same" ? { lot } : { lot_a: lotA, lot_b: lotB }),
    apply_account_multiplier: useMult,
    tp: clean(tp), sl: clean(sl),
    ...(perAccount ? { tp_a: clean(tpA), sl_a: clean(slA), tp_b: clean(tpB), sl_b: clean(slB) } : {}),
    combined_target: combinedTarget || null, combined_max_loss: combinedLoss || null,
    close_remaining_leg: closeRemaining, unmatched_policy: policy || null, confirm_live: confirmLive,
    ...(withPreviewToken && previewTokenRef.current ? { preview_token: previewTokenRef.current } : {}),
  });

  const doPreview = async (dir: typeof direction) => {
    setDirection(dir);
    setErrors(null);
    setResult(null);
    setBusy(true);
    previewTokenRef.current = null;
    try {
      const p = await api("/api/trade/quick/preview", { body: { ...body(), direction: dir } });
      keyRef.current = newIdempotencyKey(); // one key per previewed trade: repeated clicks cannot duplicate
      previewTokenRef.current = p.preview_token ?? null;
      setPreview(p);
    } catch (e: any) {
      setErrors(e.errors);
    } finally {
      setBusy(false);
    }
  };

  const execute = async () => {
    if (busy || !keyRef.current) return;
    setBusy(true);
    setErrors(null);
    try {
      const g = await api("/api/trade/quick", { body: body(true), idempotencyKey: keyRef.current });
      setResult(g);
      setPreview(null);
      keyRef.current = null;
      previewTokenRef.current = null;
    } catch (e: any) {
      setErrors(e.errors);
    } finally {
      setBusy(false);
    }
  };

  const nameOf = (id: number | "") => accounts?.find((x) => x.id === id)?.display_name ?? "—";
  const isLive = state?.mode === "live";

  return (
    <Card title="Quick Trade" actions={
      <Select className="h-8 w-48 text-xs" defaultValue="" onChange={(e) => applyTemplate(e.target.value)}>
        <option value="">Load template…</option>
        {templates?.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
      </Select>}>
      {accounts && accounts.length < 2 && (
        <p className="mb-3 text-sm text-warn">Add at least two accounts on the <Link className="underline" href="/accounts">MT5 Accounts</Link> screen. On a shared test server, use “Create 2 simulated demo accounts”.</p>
      )}
      {accounts && accounts.length >= 2 && [a, b].some((id) => id !== "" && accounts.find((x) => x.id === id)?.live?.status !== "connected") && (
        <p className="mb-3 text-sm text-warn">Buy and sell stay off until both selected accounts show Connected. Open MT5 Accounts and click Connect.</p>
      )}
      {state && !state.can_trade && (
        <p className="mb-3 text-sm text-warn">New orders are blocked: {state.block_reason || "trading is paused"}.</p>
      )}
      <div className={cn("grid gap-4", compact ? "md:grid-cols-2" : "md:grid-cols-3")}>
        <Field label="Account A"><Select value={a} onChange={(e) => setA(Number(e.target.value))}>
          {accounts?.map((x) => <option key={x.id} value={x.id}>{x.display_name} · {x.broker_name}</option>)}</Select></Field>
        <Field label="Account B"><Select value={b} onChange={(e) => setB(Number(e.target.value))}>
          {accounts?.map((x) => <option key={x.id} value={x.id}>{x.display_name} · {x.broker_name}</option>)}</Select></Field>
        <Field label="Instrument"><Select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
          {INSTRUMENTS.map((s) => <option key={s}>{s}</option>)}</Select></Field>
      </div>

      {quote && (
        <div className="mt-3 flex flex-wrap gap-4 rounded-md bg-bg px-3 py-2 font-mono text-sm">
          <span className="text-ink-dim">{quote.symbol}</span>
          <span>Bid <b className="text-sell">{quote.bid}</b></span>
          <span>Ask <b className="text-buy">{quote.ask}</b></span>
          <span className="text-ink-dim">Spread {quote.spread_points} pts</span>
          <span className="text-ink-faint">lot {quote.volume_min}–{quote.volume_max} step {quote.volume_step}</span>
        </div>
      )}

      <div className="mt-4">
        <div className="mb-2 flex flex-wrap items-center gap-3 text-xs">
          <label className="flex items-center gap-1"><input type="radio" checked={lotMode === "same"} onChange={() => setLotMode("same")} /> Same lot for both</label>
          <label className="flex items-center gap-1"><input type="radio" checked={lotMode === "individual"} onChange={() => setLotMode("individual")} /> Individual lots</label>
          <label className="flex items-center gap-1"><input type="checkbox" checked={useMult} onChange={(e) => setUseMult(e.target.checked)} /> Apply account lot multipliers</label>
        </div>
        {lotMode === "same" ? (
          <div className="flex flex-wrap items-center gap-2">
            <Input className="w-28 font-mono" type="number" step="0.01" min="0" value={lot} onChange={(e) => setLot(e.target.value)} />
            {QUICK_LOTS.map((l) => (
              <button key={l} onClick={() => setLot(l)} className={cn("h-8 rounded border px-2 font-mono text-xs",
                lot === l ? "border-accent bg-accent-soft text-accent" : "border-bg-line text-ink-dim hover:text-ink")}>{l}</button>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-3">
            <Field label="Lot A"><Input type="number" step="0.01" value={lotA} onChange={(e) => setLotA(e.target.value)} /></Field>
            <Field label="Lot B"><Input type="number" step="0.01" value={lotB} onChange={(e) => setLotB(e.target.value)} /></Field>
          </div>
        )}
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <ProtectionEditor label="Target (both accounts)" value={tp} onChange={setTp} />
        <ProtectionEditor label="Stop loss (both accounts)" value={sl} onChange={setSl} />
      </div>
      <label className="mt-3 flex items-center gap-2 text-xs text-ink-dim">
        <input type="checkbox" checked={perAccount} onChange={(e) => setPerAccount(e.target.checked)} /> Override target / stop per account
      </label>
      {perAccount && (
        <div className="mt-3 grid gap-4 md:grid-cols-2">
          <ProtectionEditor label="Target A" value={tpA} onChange={setTpA} />
          <ProtectionEditor label="Stop A" value={slA} onChange={setSlA} />
          <ProtectionEditor label="Target B" value={tpB} onChange={setTpB} />
          <ProtectionEditor label="Stop B" value={slB} onChange={setSlB} />
        </div>
      )}

      <div className="mt-4 grid gap-4 md:grid-cols-4">
        <Field label="Group profit target $"><Input type="number" min="0" placeholder="optional" value={combinedTarget} onChange={(e) => setCombinedTarget(e.target.value)} /></Field>
        <Field label="Group max loss $"><Input type="number" min="0" placeholder="optional" value={combinedLoss} onChange={(e) => setCombinedLoss(e.target.value)} /></Field>
        <Field label="If a leg fails"><Select value={policy} onChange={(e) => setPolicy(e.target.value)}>
          <option value="">Default (risk settings)</option><option value="close_unmatched">Close unmatched exposure</option>
          <option value="retry_failed">Retry failed leg (after reconcile)</option><option value="block_only">Block &amp; manual intervention</option></Select></Field>
        <Field label="Remaining leg"><label className="flex h-10 items-center gap-2 text-sm">
          <input type="checkbox" checked={closeRemaining} onChange={(e) => setCloseRemaining(e.target.checked)} /> Auto-close when other leg closes</label></Field>
      </div>

      <ErrorBox errors={errors} />
      <div className="mt-5 grid gap-3 md:grid-cols-2">
        <Button size="lg" disabled={busy || !a || !b} onClick={() => doPreview("A_BUY_B_SELL")}
          className="bg-gradient-to-r from-buy to-sell font-bold text-white hover:opacity-90">
          ACCOUNT A BUY + ACCOUNT B SELL
        </Button>
        <Button size="lg" disabled={busy || !a || !b} onClick={() => doPreview("A_SELL_B_BUY")}
          className="bg-gradient-to-r from-sell to-buy font-bold text-white hover:opacity-90">
          ACCOUNT A SELL + ACCOUNT B BUY
        </Button>
      </div>

      {result && <ExecutionResult group={result} />}

      <Modal open={!!preview} wide onClose={() => setPreview(null)}
        title={`Confirm: ${nameOf(a)} ${direction === "A_BUY_B_SELL" ? "BUY" : "SELL"} / ${nameOf(b)} ${direction === "A_BUY_B_SELL" ? "SELL" : "BUY"}`}>
        {preview && (
          <div className="space-y-4">
            <Badge tone={isLive ? "red" : "blue"}>{isLive ? "LIVE MODE — REAL ORDERS" : "DEMO MODE"}</Badge>
            <PreviewTable legs={preview.legs} />
            <ErrorBox errors={preview.errors} />
            {preview.warnings?.length > 0 && <ErrorBox errors={preview.warnings} />}
            {preview.net_exposure_lots && Number(preview.net_exposure_lots) > 0 && (
              <p className="text-xs text-amber-700">Residual net exposure: {preview.net_exposure_lots} lots</p>
            )}
            <p className="text-xs text-ink-faint">{preview.disclaimer}</p>
            {isLive && (
              <label className="flex items-center gap-2 text-sm text-warn">
                <input type="checkbox" checked={confirmLive} onChange={(e) => setConfirmLive(e.target.checked)} />
                I confirm these are real orders on live accounts.
              </label>
            )}
            <ErrorBox errors={errors} />
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setPreview(null)}>Cancel</Button>
              <Button disabled={busy || !preview.executable || (isLive && !confirmLive)} onClick={execute}>
                {busy ? "Executing…" : "Confirm & Execute"}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </Card>
  );
}

export function PreviewTable({ legs }: { legs: any[] }) {
  return (
    <Table head={["Leg", "Account", "Symbol", "Side", "Lot", "Bid / Ask", "Est. entry", "Target", "Stop", "Est. TP $", "Est. SL $", "Margin", "Spread", "Spread cost"]}>
      {legs.map((l) => (
        <tr key={l.label}>
          <Td>{l.label}</Td><Td>{l.account_name}</Td><Td className="font-mono">{l.symbol ?? "—"}</Td>
          <Td><Badge tone={l.side === "BUY" ? "green" : "red"}>{l.side}</Badge></Td>
          <Td className="font-mono">{l.volume}</Td>
          <Td className="font-mono">{l.bid ?? "—"} / {l.ask ?? "—"}</Td>
          <Td className="font-mono">{l.entry_est ?? "—"}</Td>
          <Td className="font-mono text-buy">{l.tp ?? "—"}</Td><Td className="font-mono text-sell">{l.sl ?? "—"}</Td>
          <Td className="font-mono">{money(l.tp_money_est)}</Td><Td className="font-mono">{money(l.sl_money_est)}</Td>
          <Td className="font-mono">{money(l.margin_required)}</Td><Td className="font-mono">{l.spread_points ?? "—"} pts</Td>
          <Td className="font-mono">{money(l.spread_cost_est)}</Td>
        </tr>
      ))}
      {legs.some((l) => l.warnings?.length) && (
        <tr><td colSpan={14} className="px-3 py-2 text-xs text-warn">{legs.flatMap((l) => l.warnings.map((w: string) => `${l.label}: ${w}`)).join(" · ")}</td></tr>
      )}
    </Table>
  );
}

export function ExecutionResult({ group }: { group: any }) {
  const opens = group.orders.filter((o: any) => o.purpose !== "close");
  return (
    <div className="mt-4 rounded-md border border-bg-line bg-bg p-3">
      <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
        <Link href={`/groups?code=${group.group_code}`} className="font-mono text-accent">{group.group_code}</Link>
        <Badge tone={statusTone(group.status)}>{group.status}</Badge>
        {group.exec_time_diff_ms !== null && <span className="text-ink-dim">Execution time difference: <b className="font-mono text-ink">{Number(group.exec_time_diff_ms).toFixed(1)} ms</b></span>}
      </div>
      {group.status_reason && <p className="mb-2 text-xs text-warn">{group.status_reason}</p>}
      <Table head={["Leg", "Side", "Requested", "Filled", "Req. price", "Exec. price", "Slippage", "Latency", "Ticket", "Status", "Broker"]}>
        {opens.map((o: any) => (
          <tr key={o.id}>
            <Td>{o.leg}{o.purpose === "retry" ? " (retry)" : ""}</Td><Td>{o.side}</Td><Td className="font-mono">{o.requested_volume}</Td>
            <Td className="font-mono">{o.filled_volume}</Td><Td className="font-mono">{o.requested_price ?? "—"}</Td>
            <Td className="font-mono">{o.executed_price ?? "—"}</Td><Td className="font-mono">{o.slippage_points ?? "—"}</Td>
            <Td className="font-mono">{o.latency_ms ? `${Number(o.latency_ms).toFixed(1)} ms` : "—"}</Td>
            <Td className="font-mono">{o.position_ticket ?? "—"}</Td><Td><Badge tone={statusTone(o.status)}>{o.status}</Badge></Td>
            <Td className="text-xs text-ink-dim">{o.retcode_text}</Td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

export function SummaryCards() {
  const { totals, accounts } = useLive();
  const { data: pnl } = useApi<any>("/api/pnl/combined", 5000);
  const { data: today } = useApi<any>("/api/reports/summary?period=daily", 15000);
  const currencies = new Set(accounts.map((a) => a.currency).filter(Boolean));
  const mixed = currencies.size > 1;
  const sub = mixed ? "mixed currencies — see account cards" : undefined;
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
      <Stat label="Connected accounts" value={`${totals?.connected ?? 0} / ${totals?.loaded ?? 0}`} />
      <Stat label="Active accounts" value={accounts.filter((a) => a.healthy).length} />
      <Stat label="Total balance" value={money(totals?.balance)} sub={sub} />
      <Stat label="Total credit" value={money(totals?.credit)} sub={sub} />
      <Stat label="Total equity" value={money(totals?.equity)} sub={sub} />
      <Stat label="Floating P&L" value={signed(totals?.floating)} tone={pnlClass(totals?.floating)} />
      <Stat label="Today's realized P&L" value={signed(pnl?.combined_realized_today)} tone={pnlClass(pnl?.combined_realized_today)} sub="net of commission & swap" />
      <Stat label="Open positions" value={totals?.open_positions ?? 0} />
      <Stat label="Free margin" value={money(totals?.margin_free)} sub={sub} />
      <Stat label="Today's trades" value={today?.total_trades ?? 0} />
    </div>
  );
}

export function AccountCards() {
  const { accounts } = useLive();
  const { data: meta } = useApi<Account[]>("/api/accounts", 15000);
  const name = (id: number) => meta?.find((m) => m.id === id);
  return (
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
      {accounts.map((a) => {
        const m = name(a.account_id);
        return (
          <Link key={a.account_id} href={`/accounts/${a.account_id}`} className="rounded-lg border border-bg-line bg-bg-panel p-4 hover:border-accent">
            <div className="flex items-center justify-between">
              <div className="font-semibold">{m?.display_name ?? `Account ${a.account_id}`}</div>
              <span className="flex items-center gap-1 text-xs">
                <span className={cn("h-2 w-2 rounded-full", a.healthy ? "bg-buy" : a.status === "connecting" ? "bg-warn" : "bg-sell")} />
                {a.status}{a.latency_ms !== null ? ` · ${Number(a.latency_ms).toFixed(0)} ms` : ""}
              </span>
            </div>
            <div className="text-xs text-ink-dim">{m?.broker_name} · {a.currency}{m?.is_live ? " · LIVE" : " · demo"}</div>
            <div className="mt-3 grid grid-cols-2 gap-y-1 font-mono text-sm">
              <span className="text-ink-dim">Balance</span><span className="text-right">{money(a.balance)}</span>
              <span className="text-ink-dim">Equity</span><span className="text-right">{money(a.equity)}</span>
              <span className="text-ink-dim">Floating</span><span className={cn("text-right", pnlClass(a.floating))}>{signed(a.floating)}</span>
              <span className="text-ink-dim">Free margin</span><span className="text-right">{money(a.margin_free)}</span>
              <span className="text-ink-dim">Margin lvl</span><span className="text-right">{a.margin_level ? `${money(a.margin_level, 0)}%` : "—"}</span>
              <span className="text-ink-dim">Positions</span><span className="text-right">{a.open_positions}</span>
            </div>
            {a.error && <div className="mt-2 truncate text-xs text-sell">{a.error}</div>}
          </Link>
        );
      })}
      {!accounts.length && <p className="text-sm text-ink-faint">No accounts loaded.</p>}
    </div>
  );
}

export function PnlChart({ height = 260 }: { height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const series = useRef<any>(null);
  const { pnlSeries } = useLive();
  useEffect(() => {
    let chart: any;
    let disposed = false;
    import("lightweight-charts").then(({ createChart, ColorType }) => {
      if (disposed || !ref.current) return;
      const tz = chartTimeOptions();
      chart = createChart(ref.current, {
        localization: tz.localization, height, layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#94a0b8" },
        grid: { vertLines: { color: "#1d2840" }, horzLines: { color: "#1d2840" } },
        timeScale: { timeVisible: true, secondsVisible: true, borderColor: "#1d2840", ...tz.timeScale }, rightPriceScale: { borderColor: "#1d2840" },
        autoSize: true,
      });
      series.current = chart.addBaselineSeries({
        baseValue: { type: "price", price: 0 }, topLineColor: "#16c784", bottomLineColor: "#ea3943",
        topFillColor1: "rgba(22,199,132,0.25)", topFillColor2: "rgba(22,199,132,0.02)",
        bottomFillColor1: "rgba(234,57,67,0.02)", bottomFillColor2: "rgba(234,57,67,0.25)",
      });
    });
    return () => { disposed = true; chart?.remove(); series.current = null; };
  }, [height]);
  useEffect(() => { series.current?.setData(pnlSeries as any); }, [pnlSeries]);
  return <div ref={ref} style={{ height }} />;
}

export function EmergencyPanel() {
  const { state } = useLive();
  const [busy, setBusy] = useState<string | null>(null);
  const [out, setOut] = useState<any>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const run = async (action: string) => {
    setBusy(action);
    setErrors(null);
    setConfirm(null);
    try {
      setOut(await api(`/api/emergency/${action}`, { method: "POST" }));
    } catch (e: any) {
      setErrors(e.errors);
    } finally {
      setBusy(null);
    }
  };
  const ask = (action: string) => (["close-all", "kill"].includes(action) ? setConfirm(action) : run(action));
  return (
    <Card title={<span className="flex items-center gap-2"><AlertOctagon className="h-4 w-4 text-sell" />Emergency controls</span>}
      actions={state && <Badge tone={state.kill_switch ? "red" : state.paused ? "amber" : "green"}>{state.kill_switch ? "KILL SWITCH ON" : state.paused ? "PAUSED" : "TRADING ENABLED"}</Badge>}>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Button variant="warn" disabled={!!busy} onClick={() => ask("pause")}><Pause className="h-4 w-4" />Pause trading</Button>
        <Button variant="outline" disabled={!!busy} onClick={() => ask("resume")}><Play className="h-4 w-4" />Resume trading</Button>
        <Button variant="danger" disabled={!!busy} onClick={() => ask("close-all")}><XCircle className="h-4 w-4" />Close all managed</Button>
        <Button variant="sell" disabled={!!busy} onClick={() => ask("kill")} className="font-bold"><AlertOctagon className="h-4 w-4" />KILL SWITCH</Button>
      </div>
      {busy && <p className="mt-3 text-sm text-warn">Working… waiting for broker confirmation.</p>}
      <ErrorBox errors={errors} />
      {out?.results && (
        <div className="mt-3 text-sm">
          <p className={out.all_confirmed ? "text-buy" : "text-sell"}>
            {out.all_confirmed ? "All managed positions confirmed closed by the broker." : "Some closures are NOT confirmed — check Live Positions and Trade Groups."}
          </p>
          <ul className="mt-1 space-y-0.5 font-mono text-xs text-ink-dim">
            {out.results.map((r: any, i: number) => <li key={i}>{r.trade_group ?? `acct ${r.account_id} #${r.ticket}`}: {r.confirmed_closed ? "closed ✓" : `NOT confirmed ${r.message ?? r.status ?? ""}`}</li>)}
          </ul>
        </div>
      )}
      <Modal open={!!confirm} title="Confirm emergency action" onClose={() => setConfirm(null)}>
        <p className="text-sm">{confirm === "kill"
          ? "Block all new orders, cancel managed pending orders and attempt to close ALL application-managed positions."
          : "Attempt to close ALL application-managed positions on every account."} External positions are not touched.</p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="outline" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="sell" onClick={() => confirm && run(confirm)}>Confirm</Button>
        </div>
      </Modal>
    </Card>
  );
}

export function useAccountsMap() {
  const { data } = useApi<Account[]>("/api/accounts", 30000);
  return (id: number) => data?.find((a) => a.id === id)?.display_name ?? `#${id}`;
}

export const fmtNum = num;
