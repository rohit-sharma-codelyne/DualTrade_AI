"use client";
import { useState } from "react";
import { download } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { dt, money, pnlClass, signed } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, PageTitle, Select, Stat, statusTone, Table, Td } from "@/components/ui";
import { INSTRUMENTS, useAccountsMap } from "@/components/trading";

export default function HistoryPage() {
  const [period, setPeriod] = useState("daily");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [account, setAccount] = useState("");
  const [symbol, setSymbol] = useState("");
  const [err, setErr] = useState<string[] | null>(null);
  const { data: accounts } = useApi<any[]>("/api/accounts");
  const q = new URLSearchParams({ period, ...(start && end ? { start, end } : {}), ...(account ? { account_id: account } : {}), ...(symbol ? { symbol } : {}) }).toString();
  const { data: s } = useApi<any>(`/api/reports/summary?${q}`, 10000);
  const { data: groups } = useApi<any[]>("/api/groups?limit=500", 10000);
  const acct = useAccountsMap();
  const exp = (fmt: string) => download(`/api/reports/export?format=${fmt}&${q}`, `dualtrade_report.${fmt}`).catch((e) => setErr(e.errors));

  return (
    <div className="space-y-4">
      <PageTitle title="Trade History" sub="Daily, weekly, monthly or custom reports by account, broker, symbol or trade group."
        actions={<><Button variant="outline" onClick={() => exp("csv")}>CSV</Button><Button variant="outline" onClick={() => exp("xlsx")}>Excel</Button><Button variant="outline" onClick={() => exp("pdf")}>PDF</Button></>} />
      <ErrorBox errors={err} />
      <Card>
        <div className="grid gap-3 md:grid-cols-5">
          <Field label="Period"><Select value={period} onChange={(e) => setPeriod(e.target.value)}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option><option value="yearly">Yearly</option></Select></Field>
          <Field label="From (custom)"><Input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="To (custom)"><Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
          <Field label="Account"><Select value={account} onChange={(e) => setAccount(e.target.value)}><option value="">All</option>{accounts?.map((a) => <option key={a.id} value={a.id}>{a.display_name} · {a.broker_name}</option>)}</Select></Field>
          <Field label="Symbol"><Select value={symbol} onChange={(e) => setSymbol(e.target.value)}><option value="">All</option>{INSTRUMENTS.map((x) => <option key={x}>{x}</option>)}</Select></Field>
        </div>
      </Card>
      {s && <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Total trades" value={s.total_trades} /><Stat label="Winning" value={s.winning_trades} tone="text-buy" /><Stat label="Losing" value={s.losing_trades} tone="text-sell" />
        <Stat label="Win rate" value={s.win_rate !== null ? `${s.win_rate}%` : "—"} /><Stat label="Net profit" value={signed(s.net_profit)} tone={pnlClass(s.net_profit)} />
        <Stat label="Gross profit" value={money(s.gross_profit)} /><Stat label="Gross loss" value={money(s.gross_loss)} />
        <Stat label="Commission" value={money(s.commission)} /><Stat label="Swap" value={money(s.swap)} /><Stat label="Max drawdown" value={money(s.max_drawdown)} />
        <Stat label="Avg latency" value={s.avg_execution_latency_ms !== null ? `${s.avg_execution_latency_ms} ms` : "—"} />
        <Stat label="Avg exec Δ" value={`${s.avg_exec_time_diff_ms} ms`} /><Stat label="Avg slippage" value={s.avg_slippage_points ?? "—"} sub="points" />
        <Stat label="Failed trades" value={s.failed_trades} /><Stat label="Unmatched executions" value={s.unmatched_executions} tone={s.unmatched_executions ? "text-warn" : ""} />
      </div>}
      <Card title="Trade groups">
        <Table empty={!groups?.length} head={["Group", "Status", "Instrument", "Legs", "Realized", "Exec Δ", "Opened", "Closed"]}>
          {groups?.filter((g) => (!symbol || g.instrument === symbol) && (!account || g.orders.some((o: any) => String(o.account_id) === account))).map((g) => (
            <tr key={g.id}><Td className="font-mono">{g.group_code}</Td><Td><Badge tone={statusTone(g.status)}>{g.status}</Badge></Td><Td>{g.instrument}</Td>
              <Td className="text-xs">{g.orders.filter((o: any) => o.purpose !== "close").map((o: any) => `${o.leg} ${o.side} ${o.filled_volume} ${acct(o.account_id)}`).join(" · ")}</Td>
              <Td className={`font-mono ${pnlClass(g.realized_pnl)}`}>{signed(g.realized_pnl)}</Td>
              <Td className="font-mono">{g.exec_time_diff_ms !== null ? `${Number(g.exec_time_diff_ms).toFixed(1)} ms` : "—"}</Td>
              <Td className="text-xs">{dt(g.opened_at)}</Td><Td className="text-xs">{dt(g.closed_at)}</Td></tr>))}
        </Table>
      </Card>
    </div>
  );
}
