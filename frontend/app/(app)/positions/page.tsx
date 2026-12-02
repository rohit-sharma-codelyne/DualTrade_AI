"use client";
import { useMemo, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { duration, dt, money, pnlClass, signed } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageTitle, Select, Table, Td } from "@/components/ui";

type P = any;

export default function PositionsPage() {
  const { data, reload } = useApi<P[]>("/api/positions", 1000);
  const [f, setF] = useState({ account: "", symbol: "", side: "", group: "", pnl: "", managed: "" });
  const [sel, setSel] = useState<Record<string, boolean>>({});
  const [msg, setMsg] = useState<string[] | null>(null);
  const [edit, setEdit] = useState<P | null>(null);
  const [sl, setSl] = useState("");
  const [tp, setTp] = useState("");
  const [trail, setTrail] = useState("");

  const rows = useMemo(() => (data ?? []).filter((p) =>
    (!f.account || p.account_name === f.account) && (!f.symbol || p.symbol === f.symbol) && (!f.side || p.side === f.side)
    && (!f.group || (p.trade_group ?? "").includes(f.group)) && (!f.managed || String(p.managed) === f.managed)
    && (!f.pnl || (f.pnl === "profit" ? Number(p.est_net_pnl) > 0 : Number(p.est_net_pnl) <= 0))), [data, f]);
  const k = (p: P) => `${p.account_id}:${p.ticket}`;
  const opts = (key: string) => Array.from(new Set((data ?? []).map((p) => p[key]).filter(Boolean)));

  const act = async (fn: () => Promise<any>) => {
    setMsg(null);
    try { const r = await fn(); if (r?.message) setMsg([r.message]); if (Array.isArray(r)) setMsg(r.map((x) => `#${x.ticket}: ${x.message}`)); reload(); }
    catch (e: any) { setMsg(e.errors); }
  };
  const close = (p: P) => act(() => api("/api/positions/close", { body: { account_id: p.account_id, ticket: p.ticket } }));
  const closePair = (p: P) => act(() => api(`/api/groups/${p.trade_group}/close`, { method: "POST" }).then((r) => ({ message: r.confirmed_closed ? `${p.trade_group} closed (broker confirmed)` : `${p.trade_group}: close NOT confirmed` })));
  const closeSelected = () => act(() => api("/api/positions/close-selected", { body: { positions: rows.filter((p) => sel[k(p)]).map((p) => ({ account_id: p.account_id, ticket: p.ticket })) } }));
  const closeAll = () => confirm("Close ALL application-managed positions?") && act(() => api("/api/emergency/close-all", { method: "POST" }).then((r) => ({ message: r.all_confirmed ? "All managed positions closed (confirmed)" : "Some closures NOT confirmed" })));
  const saveEdit = () => edit && act(async () => {
    await api("/api/positions/modify", { body: { account_id: edit.account_id, ticket: edit.ticket, sl: sl || null, tp: tp || null } });
    if (trail) await api("/api/positions/trailing", { body: { account_id: edit.account_id, ticket: edit.ticket, distance_points: Number(trail) } });
    setEdit(null);
    return { message: "Modification accepted by broker" };
  });

  const totals = rows.reduce((t, p) => ({ pnl: t.pnl + Number(p.floating_pnl), net: t.net + Number(p.est_net_pnl) }), { pnl: 0, net: 0 });

  return (
    <div className="space-y-4">
      <PageTitle title="Live Positions" sub="All open positions across connected accounts. External positions are never modified without explicit authorization."
        actions={<>
          <Button variant="outline" disabled={!Object.values(sel).some(Boolean)} onClick={closeSelected}>Close selected</Button>
          <Button variant="danger" onClick={closeAll}>Close all managed</Button>
        </>} />
      <Card>
        <div className="mb-3 grid gap-2 md:grid-cols-6">
          <Select value={f.account} onChange={(e) => setF({ ...f, account: e.target.value })}><option value="">All accounts</option>{opts("account_name").map((x) => <option key={x}>{x}</option>)}</Select>
          <Select value={f.symbol} onChange={(e) => setF({ ...f, symbol: e.target.value })}><option value="">All symbols</option>{opts("symbol").map((x) => <option key={x}>{x}</option>)}</Select>
          <Select value={f.side} onChange={(e) => setF({ ...f, side: e.target.value })}><option value="">Buy & sell</option><option>BUY</option><option>SELL</option></Select>
          <Input placeholder="Trade group" value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })} />
          <Select value={f.pnl} onChange={(e) => setF({ ...f, pnl: e.target.value })}><option value="">Profit & loss</option><option value="profit">In profit</option><option value="loss">In loss</option></Select>
          <Select value={f.managed} onChange={(e) => setF({ ...f, managed: e.target.value })}><option value="">Managed & external</option><option value="true">DualTrade managed</option><option value="false">External</option></Select>
        </div>
        <ErrorBox errors={msg?.some((m) => m.includes("NOT")) ? msg : null} />
        {msg && !msg.some((m) => m.includes("NOT")) && <p className="mb-2 text-sm text-buy">{msg.join(" · ")}</p>}
        <Table empty={!rows.length} head={["", "Group", "Account", "Broker", "Symbol", "Side", "Lot", "Entry", "Current", "Target", "Stop", "Floating", "Comm.", "Swap", "Est. net", "Opened", "Duration", "Source", "Actions"]}>
          {rows.map((p) => (
            <tr key={k(p)} className={p.managed ? "" : "opacity-70"}>
              <Td><input type="checkbox" disabled={!p.managed} checked={!!sel[k(p)]} onChange={(e) => setSel({ ...sel, [k(p)]: e.target.checked })} /></Td>
              <Td className="font-mono text-xs">{p.trade_group ?? "—"}{p.leg ? ` · ${p.leg}` : ""}</Td>
              <Td>{p.account_name}</Td><Td className="text-xs text-ink-dim">{p.broker}</Td><Td className="font-mono">{p.symbol}</Td>
              <Td><Badge tone={p.side === "BUY" ? "green" : "red"}>{p.side}</Badge></Td>
              <Td className="font-mono">{p.volume}</Td><Td className="font-mono">{p.entry_price}</Td><Td className="font-mono">{p.current_price}</Td>
              <Td className="font-mono text-buy">{p.tp ?? "—"}</Td><Td className="font-mono text-sell">{p.sl ?? "—"}</Td>
              <Td className={`font-mono ${pnlClass(p.floating_pnl)}`}>{signed(p.floating_pnl)}</Td>
              <Td className="font-mono">{money(p.commission)}</Td><Td className="font-mono">{money(p.swap)}</Td>
              <Td className={`font-mono ${pnlClass(p.est_net_pnl)}`}>{signed(p.est_net_pnl)}</Td>
              <Td className="text-xs">{dt(p.open_time)}</Td><Td className="text-xs">{duration(p.duration_seconds)}</Td>
              <Td>{p.managed ? <Badge tone="blue">DualTrade</Badge> : <Badge tone="amber">External</Badge>}</Td>
              <Td>{p.managed && <div className="flex gap-1">
                <Button size="sm" variant="outline" onClick={() => close(p)}>Close</Button>
                {p.trade_group && <Button size="sm" variant="outline" onClick={() => closePair(p)}>Close pair</Button>}
                <Button size="sm" variant="ghost" onClick={() => { setEdit(p); setSl(p.sl ?? ""); setTp(p.tp ?? ""); setTrail(""); }}>Modify</Button>
                <Button size="sm" variant="ghost" onClick={() => act(() => api("/api/positions/breakeven", { body: { account_id: p.account_id, ticket: p.ticket } }).then(() => ({ message: "Stop moved to break-even" })))}>B/E</Button>
              </div>}</Td>
            </tr>
          ))}
        </Table>
        <div className="mt-3 flex gap-6 text-sm"><span>Floating: <b className={pnlClass(totals.pnl)}>{signed(totals.pnl)}</b></span><span>Est. net: <b className={pnlClass(totals.net)}>{signed(totals.net)}</b></span>
          <span className="text-xs text-ink-faint">Est. net = floating + swap + entry commission + estimated exit commission. Realized results may differ.</span></div>
      </Card>
      <Modal open={!!edit} title={`Modify #${edit?.ticket}`} onClose={() => setEdit(null)}>
        <div className="space-y-3">
          <Field label="Stop loss price"><Input value={sl} onChange={(e) => setSl(e.target.value)} /></Field>
          <Field label="Target price"><Input value={tp} onChange={(e) => setTp(e.target.value)} /></Field>
          <Field label="Trailing stop distance (points)" hint="Optional. Server-side trailing moves the broker SL only in your favour."><Input value={trail} onChange={(e) => setTrail(e.target.value)} /></Field>
          <div className="flex justify-end gap-2"><Button variant="outline" onClick={() => setEdit(null)}>Cancel</Button><Button onClick={saveEdit}>Apply</Button></div>
        </div>
      </Modal>
    </div>
  );
}
