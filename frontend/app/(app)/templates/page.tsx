"use client";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { money } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageTitle, Select, Table, Td } from "@/components/ui";
import { INSTRUMENTS, ProtectionEditor, useAccountsMap, type Protection } from "@/components/trading";

const blank = { name: "", symbol: "XAUUSD", mode: "reverse_2", tp: { mode: "money", value: "250" } as Protection, sl: { mode: "money", value: "250" } as Protection,
  combined_target: "", combined_max_loss: "", max_spread_points: "", max_exec_delay_ms: "", close_remaining_leg: true, lot: "0.50", a: "", b: "" };

export default function TemplatesPage() {
  const { data, reload } = useApi<any[]>("/api/templates");
  const { data: accounts } = useApi<any[]>("/api/accounts");
  const acct = useAccountsMap();
  const [f, setF] = useState<any>(null);
  const [errors, setErrors] = useState<string[] | null>(null);

  const edit = (t?: any) => setF(t ? { ...blank, ...t, id: t.id, tp: t.tp, sl: t.sl, lot: t.legs[0]?.lot ?? "0.10", a: t.legs[0]?.account_id ?? "", b: t.legs[1]?.account_id ?? "",
    combined_target: t.combined_target ?? "", combined_max_loss: t.combined_max_loss ?? "", max_spread_points: t.max_spread_points ?? "", max_exec_delay_ms: t.max_exec_delay_ms ?? "" } : { ...blank });
  const save = async () => {
    const body = { name: f.name, symbol: f.symbol, mode: f.mode, tp: f.tp?.value ? f.tp : null, sl: f.sl?.value ? f.sl : null,
      combined_target: f.combined_target || null, combined_max_loss: f.combined_max_loss || null,
      max_spread_points: f.max_spread_points ? Number(f.max_spread_points) : null, max_exec_delay_ms: f.max_exec_delay_ms ? Number(f.max_exec_delay_ms) : null,
      close_remaining_leg: f.close_remaining_leg,
      legs: f.legs && f.mode !== "reverse_2" ? f.legs : [
        { account_id: f.a ? Number(f.a) : null, leg_label: "A", side: "BUY", lot: f.lot, priority: 0 },
        { account_id: f.b ? Number(f.b) : null, leg_label: "B", side: "SELL", lot: f.lot, priority: 1 }] };
    try { await api(f.id ? `/api/templates/${f.id}` : "/api/templates", { method: f.id ? "PUT" : "POST", body }); setF(null); reload(); }
    catch (e: any) { setErrors(e.errors); }
  };

  return (
    <div className="space-y-4">
      <PageTitle title="Trading Templates" sub="Reusable configurations; select them from the Quick Trade panel."
        actions={<><Link href="/trade/advanced"><Button variant="outline">Build multi-account template</Button></Link><Button onClick={() => edit()}>+ New template</Button></>} />
      <ErrorBox errors={errors} />
      <Card>
        <Table empty={!data?.length} head={["Name", "Symbol", "Mode", "Legs", "Target", "Stop", "Group target", "Group stop", "Max spread", "Max delay", "Close remaining", ""]}>
          {data?.map((t) => (
            <tr key={t.id}>
              <Td className="font-semibold">{t.name}</Td><Td>{t.symbol}</Td><Td className="text-xs">{t.mode}</Td>
              <Td className="text-xs">{t.legs.map((l: any) => `${l.leg_label}:${l.side} ${l.lot}${l.account_id ? ` (${acct(l.account_id)})` : ""}`).join(" · ")}</Td>
              <Td>{t.tp ? `${t.tp.value} ${t.tp.mode}` : "—"}</Td><Td>{t.sl ? `${t.sl.value} ${t.sl.mode}` : "—"}</Td>
              <Td>{money(t.combined_target)}</Td><Td>{money(t.combined_max_loss)}</Td><Td>{t.max_spread_points ?? "—"}</Td><Td>{t.max_exec_delay_ms ?? "—"}</Td>
              <Td><Badge tone={t.close_remaining_leg ? "green" : "gray"}>{t.close_remaining_leg ? "enabled" : "disabled"}</Badge></Td>
              <Td><div className="flex gap-1">
                <Button size="sm" variant="outline" onClick={() => edit(t)}>Edit</Button>
                <Button size="sm" variant="ghost" onClick={() => api(`/api/templates/${t.id}/duplicate`, { method: "POST" }).then(reload)}>Duplicate</Button>
                <Button size="sm" variant="ghost" onClick={() => confirm("Delete template?") && api(`/api/templates/${t.id}`, { method: "DELETE" }).then(reload)}>Delete</Button>
              </div></Td>
            </tr>
          ))}
        </Table>
      </Card>
      <Modal wide open={!!f} title={f?.id ? "Edit template" : "New template"} onClose={() => setF(null)}>
        {f && <div className="space-y-4">
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Template name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Gold Reverse Trading" /></Field>
            <Field label="Symbol"><Select value={f.symbol} onChange={(e) => setF({ ...f, symbol: e.target.value })}>{INSTRUMENTS.map((s) => <option key={s}>{s}</option>)}</Select></Field>
            <Field label="Lot size"><Input value={f.lot} onChange={(e) => setF({ ...f, lot: e.target.value })} /></Field>
            {f.mode === "reverse_2" && <>
              <Field label="Account A (BUY)"><Select value={f.a} onChange={(e) => setF({ ...f, a: e.target.value })}><option value="">choose at trade time</option>{accounts?.map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}</Select></Field>
              <Field label="Account B (SELL)"><Select value={f.b} onChange={(e) => setF({ ...f, b: e.target.value })}><option value="">choose at trade time</option>{accounts?.map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}</Select></Field>
            </>}
            <Field label="Max spread (points)"><Input value={f.max_spread_points} onChange={(e) => setF({ ...f, max_spread_points: e.target.value })} /></Field>
            <Field label="Max execution delay (ms)"><Input value={f.max_exec_delay_ms} onChange={(e) => setF({ ...f, max_exec_delay_ms: e.target.value })} /></Field>
            <Field label="Combined target $"><Input value={f.combined_target} onChange={(e) => setF({ ...f, combined_target: e.target.value })} /></Field>
            <Field label="Combined stop $"><Input value={f.combined_max_loss} onChange={(e) => setF({ ...f, combined_max_loss: e.target.value })} /></Field>
          </div>
          <div className="grid gap-3 md:grid-cols-2"><ProtectionEditor label="Target" value={f.tp} onChange={(p) => setF({ ...f, tp: p })} /><ProtectionEditor label="Stop loss" value={f.sl} onChange={(p) => setF({ ...f, sl: p })} /></div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.close_remaining_leg} onChange={(e) => setF({ ...f, close_remaining_leg: e.target.checked })} /> Close remaining leg</label>
          <ErrorBox errors={errors} />
          <div className="flex justify-end"><Button onClick={save} disabled={!f.name}>Save template</Button></div>
        </div>}
      </Modal>
    </div>
  );
}
