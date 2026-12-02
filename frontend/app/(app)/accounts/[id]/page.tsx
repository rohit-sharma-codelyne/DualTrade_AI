"use client";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { money, pnlClass, signed } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, PageTitle, Select, Stat, statusTone } from "@/components/ui";

export default function AccountDetails() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: a, reload, loading, error } = useApi<any>(`/api/accounts/${id}`, 2000);
  const [edit, setEdit] = useState<any>({});
  const [errors, setErrors] = useState<string[] | null>(null);
  const [saved, setSaved] = useState(false);
  if (loading && !a) return <p className="text-sm text-ink-dim">Loading account…</p>;
  if (error && !a) return <ErrorBox errors={[error]} />;
  if (!a) return null;
  const l = a.live;
  const save = async () => {
    setErrors(null);
    try { await api(`/api/accounts/${id}`, { method: "PATCH", body: edit }); setEdit({}); setSaved(true); reload(); }
    catch (e: any) { setErrors(e.errors); }
  };
  const v = (k: string) => (k in edit ? edit[k] : a[k] ?? "");
  return (
    <div className="space-y-5">
      <PageTitle title={a.display_name} sub={`${a.broker_name} · ${a.server} · login ${a.login}`}
        actions={<>
          <Badge tone={a.is_live ? "red" : "blue"}>{a.is_live ? "LIVE" : "DEMO"}</Badge>
          <Badge tone={statusTone(l.status)}>{l.status}</Badge>
          <Button variant="outline" onClick={() => api(`/api/accounts/${id}/${l.status === "connected" ? "disconnect" : "connect"}`, { method: "POST" }).then(reload).catch((e) => setErrors(e.errors))}>
            {l.status === "connected" ? "Disconnect" : "Connect"}</Button>
          <Button variant="danger" onClick={async () => { if (!confirm("Remove this account?")) return;
            try { await api(`/api/accounts/${id}`, { method: "DELETE" }); router.push("/accounts"); } catch (e: any) { setErrors(e.errors); } }}>Remove</Button>
        </>} />
      <ErrorBox errors={errors} />
      {l.error && <ErrorBox errors={[l.error]} />}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Balance" value={money(l.balance)} sub={l.currency} /><Stat label="Credit" value={money(l.credit)} />
        <Stat label="Equity" value={money(l.equity)} /><Stat label="Floating" value={signed(l.floating)} tone={pnlClass(l.floating)} />
        <Stat label="Used margin" value={money(l.margin)} /><Stat label="Free margin" value={money(l.margin_free)} />
        <Stat label="Margin level" value={l.margin_level ? `${money(l.margin_level, 0)}%` : "—"} />
        <Stat label="Leverage" value={l.leverage ? `1:${l.leverage}` : "—"} /><Stat label="Open positions" value={l.open_positions ?? 0} />
        <Stat label="Latency" value={l.latency_ms ? `${Number(l.latency_ms).toFixed(0)} ms` : "—"} sub={l.last_sync ? `synced ${new Date(l.last_sync).toLocaleTimeString()}` : undefined} />
      </div>
      <Card title="Account settings">
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="Display name"><Input value={v("display_name")} onChange={(e) => setEdit({ ...edit, display_name: e.target.value })} /></Field>
          <Field label="Default lot"><Input value={v("default_lot")} onChange={(e) => setEdit({ ...edit, default_lot: e.target.value })} /></Field>
          <Field label="Lot multiplier"><Input value={v("lot_multiplier")} onChange={(e) => setEdit({ ...edit, lot_multiplier: e.target.value })} /></Field>
          <Field label="Max lot"><Input value={v("max_lot")} onChange={(e) => setEdit({ ...edit, max_lot: e.target.value || null })} /></Field>
          <Field label="Category"><Select value={v("category")} onChange={(e) => setEdit({ ...edit, category: e.target.value })}><option value="normal">Normal</option><option value="credit">Credit</option><option value="other">Other</option></Select></Field>
          <Field label="Terminal path"><Input value={v("terminal_path")} onChange={(e) => setEdit({ ...edit, terminal_path: e.target.value })} /></Field>
          <Field label="Worker URL"><Input value={v("worker_url")} onChange={(e) => setEdit({ ...edit, worker_url: e.target.value })} /></Field>
          <Field label="New worker secret" hint="Leave blank to keep current. Paste a new secret then restart the worker with it.">
            <Input type="text" autoComplete="off" value={edit.worker_secret ?? ""} onChange={(e) => setEdit({ ...edit, worker_secret: e.target.value || undefined })} />
          </Field>
          <Field label="New MT5 password" hint="Leave blank to keep the current one"><Input type="password" autoComplete="new-password" value={edit.password ?? ""} onChange={(e) => setEdit({ ...edit, password: e.target.value || undefined })} /></Field>
          <Field label="Notes"><Input value={v("notes")} onChange={(e) => setEdit({ ...edit, notes: e.target.value })} /></Field>
        </div>
        {a.connector === "mt5_worker" && a.worker_url && (
          <p className="mt-3 text-xs text-ink-dim">Worker URL: <span className="font-mono text-ink">{a.worker_url}</span>. After changing the secret, restart that worker with the same secret before Reconnect.</p>
        )}
        <div className="mt-4 space-y-2 text-sm">
          <label className="flex items-center gap-2"><input type="checkbox" checked={!!v("trading_enabled")} onChange={(e) => setEdit({ ...edit, trading_enabled: e.target.checked })} /> Trading enabled</label>
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={!!v("hedging_terms_acknowledged")} onChange={(e) => setEdit({ ...edit, hedging_terms_acknowledged: e.target.checked })} />
            <span>I have verified that this broker&apos;s terms permit holding opposite positions across separate accounts (required for reverse / hedged groups). For accounts with promotional credit, I have confirmed this usage does not breach the bonus terms. DualTrade does not support bypassing broker restrictions.</span></label>
        </div>
        <div className="mt-4 flex items-center justify-end gap-3">{saved && <span className="text-sm text-buy">Saved</span>}<Button onClick={save} disabled={!Object.keys(edit).length}>Save changes</Button></div>
      </Card>
    </div>
  );
}
