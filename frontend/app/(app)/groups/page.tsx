"use client";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { dt, money, pnlClass, signed } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Modal, PageTitle, Select, statusTone, Table, Td } from "@/components/ui";
import { ExecutionResult, useAccountsMap } from "@/components/trading";

const STATUSES = ["", "Active", "Partially Executed", "Closing", "Closed", "Failed", "Reconciliation Required", "Executing", "Validating", "Created"];

function Groups() {
  const params = useSearchParams();
  const [status, setStatus] = useState("");
  const { data, reload } = useApi<any[]>(`/api/groups${status ? `?status=${encodeURIComponent(status)}` : ""}`, 2000);
  const [open, setOpen] = useState<any>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const acct = useAccountsMap();

  useEffect(() => {
    const code = params.get("code");
    if (code) api(`/api/groups/${code}`).then(setOpen).catch(() => {});
  }, [params]);

  const act = async (path: string) => {
    setErrors(null);
    try { await api(path, { method: "POST" }); reload(); if (open) setOpen(await api(`/api/groups/${open.group_code}`)); }
    catch (e: any) { setErrors(e.errors); }
  };

  return (
    <div className="space-y-4">
      <PageTitle title="Trade Groups" sub="Every multi-account trade is linked by a Trade Group ID."
        actions={<Select className="w-56" value={status} onChange={(e) => setStatus(e.target.value)}>{STATUSES.map((s) => <option key={s} value={s}>{s || "All statuses"}</option>)}</Select>} />
      <Card>
        <Table empty={!data?.length} head={["Group ID", "Mode", "Instrument", "Accounts", "Buy qty", "Sell qty", "Net", "Floating", "Realized", "Exec Δ", "Target", "Max loss", "Status", "Created"]}>
          {data?.map((g) => (
            <tr key={g.id} className="cursor-pointer hover:bg-bg-raised" onClick={() => setOpen(g)}>
              <Td className="font-mono text-accent">{g.group_code}</Td><Td className="text-xs">{g.mode}</Td><Td>{g.instrument}</Td><Td>{g.accounts}</Td>
              <Td className="font-mono">{g.total_buy}</Td><Td className="font-mono">{g.total_sell}</Td>
              <Td className={`font-mono ${Number(g.net_exposure) ? "text-warn" : ""}`}>{g.net_exposure}</Td>
              <Td className={`font-mono ${pnlClass(g.floating_pnl)}`}>{["Active", "Partially Executed"].includes(g.status) ? signed(g.floating_pnl) : "—"}</Td>
              <Td className={`font-mono ${pnlClass(g.realized_pnl)}`}>{signed(g.realized_pnl)}</Td>
              <Td className="font-mono">{g.exec_time_diff_ms !== null ? `${Number(g.exec_time_diff_ms).toFixed(1)} ms` : "—"}</Td>
              <Td className="font-mono">{money(g.combined_target)}</Td><Td className="font-mono">{money(g.combined_max_loss)}</Td>
              <Td><Badge tone={statusTone(g.status)}>{g.status}</Badge></Td><Td className="text-xs">{dt(g.created_at)}</Td>
            </tr>
          ))}
        </Table>
      </Card>
      <Modal wide open={!!open} title={open?.group_code ?? ""} onClose={() => setOpen(null)}>
        {open && (
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap gap-4">
              <Badge tone={statusTone(open.status)}>{open.status}</Badge>
              <span>Accounts: {Array.from(new Set(open.orders.map((o: any) => o.account_id))).map((id: any) => acct(id)).join(", ")}</span>
              <span>Policy: {open.unmatched_policy}</span><span>Close remaining leg: {open.close_remaining_leg ? "yes" : "no"}</span>
              <span>Max float +{money(open.max_floating_profit)} / {money(open.max_floating_loss)}</span>
            </div>
            {open.status_reason && <p className="text-warn">{open.status_reason}</p>}
            <ExecutionResult group={open} />
            {open.orders.some((o: any) => o.purpose === "close") && (
              <Table head={["Close", "Account", "Ticket", "Price", "Latency", "Status"]}>
                {open.orders.filter((o: any) => o.purpose === "close").map((o: any) => (
                  <tr key={o.id}><Td>{o.tag}</Td><Td>{acct(o.account_id)}</Td><Td className="font-mono">{o.position_ticket}</Td>
                    <Td className="font-mono">{o.executed_price ?? "—"}</Td><Td className="font-mono">{o.latency_ms ? `${Number(o.latency_ms).toFixed(1)} ms` : "—"}</Td>
                    <Td><Badge tone={statusTone(o.status)}>{o.status}</Badge></Td></tr>))}
              </Table>
            )}
            <ErrorBox errors={errors} />
            <div className="flex flex-wrap justify-end gap-2">
              {["Executing", "Reconciliation Required"].includes(open.status) && (
                <Button variant="warn" onClick={() => act(`/api/groups/${open.group_code}/reconcile`)}>
                  {open.status === "Executing" ? "Recover stuck execution" : "Re-check broker state"}
                </Button>
              )}
              {["Active", "Partially Executed", "Reconciliation Required", "Closing"].includes(open.status) &&
                <Button variant="sell" onClick={() => confirm(`Close all legs of ${open.group_code}?`) && act(`/api/groups/${open.group_code}/close`)}>Close trade group</Button>}
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

export default function GroupsPage() {
  return <Suspense><Groups /></Suspense>;
}
