"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { money } from "@/lib/format";
import { useLive } from "@/lib/live";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageTitle, Select, statusTone, Table, Td } from "@/components/ui";

const EMPTY = {
  display_name: "", login: "", password: "", broker_name: "", server: "", currency: "USD", account_type: "standard",
  is_live: false, category: "normal", terminal_path: "", connector: "mt5_worker", worker_url: "", worker_secret: "",
  default_lot: "0.10", lot_multiplier: "1", max_lot: "", trading_enabled: true, notes: "",
  acknowledge_hedging: false, auto_connect: false,
};

type WorkerSetup = {
  worker_url: string;
  worker_secret: string;
  generated: boolean;
  port: number;
  start_command_powershell: string;
  start_command_bash: string;
  health_url: string;
  note: string;
  workers_on_app_host?: boolean;
  worker_public_host?: string | null;
};

function CopyBox({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-ink-dim">{label}</span>
        <Button type="button" size="sm" variant="outline" onClick={async () => {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}>{copied ? "Copied" : "Copy"}</Button>
      </div>
      <pre className="overflow-x-auto rounded-md bg-bg p-3 font-mono text-xs text-ink whitespace-pre-wrap break-all">{value}</pre>
    </div>
  );
}

function AccountForm({ onDone }: { onDone: (created?: any) => void }) {
  const [f, setF] = useState<any>(EMPTY);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [probe, setProbe] = useState<any>(null);
  const [setup, setSetup] = useState<WorkerSetup | null>(null);
  const set = (k: string, v: any) => setF((prev: any) => ({ ...prev, [k]: v }));

  const loadBootstrap = async () => {
    try {
      const b = await api("/api/accounts/worker-bootstrap");
      setSetup(b);
      setF((prev: any) => ({
        ...prev,
        connector: "mt5_worker",
        worker_url: b.worker_url,
        worker_secret: b.worker_secret,
      }));
      setProbe(null);
    } catch (err: any) {
      setErrors(err.errors);
    }
  };

  useEffect(() => { loadBootstrap(); }, []);

  const checkWorker = async () => {
    setErrors(null);
    setBusy(true);
    try {
      const r = await api("/api/accounts/check-worker", {
        body: { worker_url: f.worker_url, worker_secret: f.worker_secret || null },
      });
      setProbe(r);
      if (!r.reachable) setErrors([r.error || "Worker is not reachable. Start it with the command below first."]);
      else if (r.rpc_ok === false) setErrors([r.error || "Worker is up but secret/RPC check failed."]);
    } catch (err: any) {
      setErrors(err.errors);
    } finally {
      setBusy(false);
    }
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrors(null);
    try {
      const body = {
        ...f,
        login: Number(f.login),
        max_lot: f.max_lot || null,
        terminal_path: f.terminal_path || null,
        worker_url: f.connector === "mt5_worker" ? (f.worker_url || null) : null,
        worker_secret: f.connector === "mt5_worker" ? (f.worker_secret || null) : null,
        auto_connect: !!f.auto_connect,
        acknowledge_hedging: !!f.acknowledge_hedging,
      };
      const created = await api("/api/accounts", { body });
      if (created.connect_ok === false) {
        setErrors([created.connect_error || "Account saved, but Connect failed. Start the worker, then click Connect in the list."]);
      }
      onDone(created);
    } catch (err: any) {
      setErrors(err.errors);
    } finally {
      setBusy(false);
    }
  };

  const remote = setup?.workers_on_app_host === false;
  return (
    <form onSubmit={submit} className="space-y-4" autoComplete="off">
      <div className="rounded-md border border-bg-line bg-bg/50 p-3 text-sm text-ink-dim">
        <p className="font-medium text-ink">Login details, then one command</p>
        <p className="mt-1">Display name, login, password, broker, and the exact server name. After save, copy the PowerShell command, run it on the PC where that MT5 terminal is open, then click Connect in the list.</p>
        {remote && (
          <p className="mt-2 text-warn">
            This app runs on a Linux server. MT5 workers run on a separate Windows machine (
            {setup?.worker_public_host || (setup?.worker_url ? new URL(setup.worker_url).host : "set WORKER_PUBLIC_HOST on the server")}).
            Testers use Demo Account A/B in the browser—no PowerShell. Live MT5: an admin installs workers on the Windows host once; users only add login credentials and the Worker URL shown above.
          </p>
        )}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Display name"><Input required value={f.display_name} onChange={(e) => set("display_name", e.target.value)} placeholder="Exness Demo A" /></Field>
        <Field label="MT5 login ID"><Input required inputMode="numeric" value={f.login} onChange={(e) => set("login", e.target.value)} /></Field>
        <Field label="MT5 trading password" hint="Encrypted on the server. Never shown again."><Input required type="password" autoComplete="new-password" value={f.password} onChange={(e) => set("password", e.target.value)} /></Field>
        <Field label="Broker name"><Input required value={f.broker_name} onChange={(e) => set("broker_name", e.target.value)} placeholder="Exness" /></Field>
        <Field label="Broker server"><Input required value={f.server} onChange={(e) => set("server", e.target.value)} placeholder="Exact server from MT5" /></Field>
        <Field label="Demo / Live" hint="Live accounts can connect now. Orders need Live Mode in Settings.">
          <Select value={String(f.is_live)} onChange={(e) => set("is_live", e.target.value === "true")}>
            <option value="false">Demo account</option>
            <option value="true">Live account</option>
          </Select>
        </Field>
      </div>

      {f.connector === "mt5_worker" && remote && (
        <Field label="Worker URL this server can reach" hint="Example: http://203.0.113.8:9101 — not 127.0.0.1">
          <Input required value={f.worker_url} onChange={(e) => set("worker_url", e.target.value)} />
        </Field>
      )}

      <details className="rounded-md border border-bg-line p-3 text-sm">
        <summary className="cursor-pointer font-medium text-ink">More options</summary>
        <div className="mt-3 grid gap-3 md:grid-cols-3">
          <Field label="Account currency"><Input maxLength={3} value={f.currency} onChange={(e) => set("currency", e.target.value.toUpperCase())} /></Field>
          <Field label="Account type"><Input value={f.account_type} onChange={(e) => set("account_type", e.target.value)} /></Field>
          <Field label="Category"><Select value={f.category} onChange={(e) => set("category", e.target.value)}><option value="normal">Normal</option><option value="credit">Credit</option><option value="other">Other</option></Select></Field>
          <Field label="Connector"><Select value={f.connector} onChange={(e) => {
            const connector = e.target.value;
            set("connector", connector);
            if (connector === "mt5_worker") loadBootstrap();
            else setSetup(null);
          }}>
            <option value="mt5_worker">MT5 terminal worker</option>
            <option value="simulator">Built-in simulator</option>
          </Select></Field>
          <Field label="MT5 terminal path"><Input value={f.terminal_path} onChange={(e) => set("terminal_path", e.target.value)} placeholder="C:\MT5\AccountA\terminal64.exe" /></Field>
          <Field label="Default lot"><Input type="number" step="0.01" value={f.default_lot} onChange={(e) => set("default_lot", e.target.value)} /></Field>
          <Field label="Lot multiplier"><Input type="number" step="0.01" value={f.lot_multiplier} onChange={(e) => set("lot_multiplier", e.target.value)} /></Field>
          <Field label="Max lot (optional)"><Input type="number" step="0.01" value={f.max_lot} onChange={(e) => set("max_lot", e.target.value)} /></Field>
          <Field label="Notes"><Input value={f.notes} onChange={(e) => set("notes", e.target.value)} /></Field>
        </div>
        {f.connector === "mt5_worker" && (
          <div className="mt-3 space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="Worker URL"><Input value={f.worker_url} onChange={(e) => set("worker_url", e.target.value)} /></Field>
              <Field label="Worker secret"><Input value={f.worker_secret} onChange={(e) => set("worker_secret", e.target.value)} /></Field>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" onClick={loadBootstrap} disabled={busy}>Regenerate secret</Button>
              <Button type="button" variant="outline" onClick={checkWorker} disabled={busy || !f.worker_url}>Check worker</Button>
              {probe?.reachable && <Badge tone="green">worker up</Badge>}
              {probe?.rpc_ok === true && <Badge tone="green">secret OK</Badge>}
              {probe?.rpc_ok === false && <Badge tone="red">secret failed</Badge>}
            </div>
          </div>
        )}
      </details>

      <div className="space-y-2 text-sm">
        <label className="flex items-center gap-2"><input type="checkbox" checked={f.trading_enabled} onChange={(e) => set("trading_enabled", e.target.checked)} /> Trading enabled</label>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" required checked={f.acknowledge_hedging} onChange={(e) => set("acknowledge_hedging", e.target.checked)} />
          <span>This broker allows opposite positions on separate accounts (required for buy on one account and sell on the other).</span></label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={f.auto_connect} onChange={(e) => set("auto_connect", e.target.checked)} /> Connect now (only if the worker is already running)</label>
      </div>
      {f.is_live && (
        <p className="rounded-md border border-sell/30 bg-sell/5 px-3 py-2 text-sm text-sell">
          Live account: Connect/Test works now. Placing trades requires Settings → Activate Live Mode (2FA) + Resume.
        </p>
      )}
      <ErrorBox errors={errors} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={() => onDone()}>Cancel</Button>
        <Button disabled={busy}>{busy ? "Saving…" : "Create account"}</Button>
      </div>
    </form>
  );
}

export default function AccountsPage() {
  const { data, reload } = useApi<any[]>("/api/accounts", 3000);
  const { data: mappings, reload: reloadMaps } = useApi<any[]>("/api/symbol-mappings");
  const { state } = useLive();
  const [adding, setAdding] = useState(false);
  const [createdSetup, setCreatedSetup] = useState<WorkerSetup | null>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [map, setMap] = useState({ account_id: "", instrument: "XAUUSD", broker_symbol: "" });
  const [refAcct, setRefAcct] = useState("");

  const act = async (id: number, action: string, method = "POST") => {
    setErrors(null);
    try {
      const r = await api(`/api/accounts/${id}${action ? `/${action}` : ""}`, { method });
      if (action === "test") setErrors(r.ok ? null : [r.error]), alert(r.ok ? `OK · round trip ${r.round_trip_ms} ms · ${r.server} · leverage 1:${r.leverage}` : `Failed: ${r.error}`);
      reload();
    } catch (e: any) { setErrors(e.errors); }
  };

  return (
    <div className="space-y-5">
      <PageTitle title="MT5 Accounts" sub="For a shared test, create the two simulated accounts and use Quick Trade. Real MT5 needs the terminal worker running on a Windows PC this server can reach."
        actions={<>
          {state?.mode === "demo" && <Button variant="outline" onClick={() => api("/api/demo/seed", { method: "POST" }).then(reload)}>Create 2 simulated demo accounts</Button>}
          <Button onClick={() => { setCreatedSetup(null); setAdding(true); }}>+ Add New Account</Button>
        </>} />
      {state?.mode === "demo" && (
        <p className="text-sm text-ink-dim">Platform is in <b>Demo Mode</b>. You can add and connect live broker accounts now; live trades stay blocked until you activate Live Mode in Settings.</p>
      )}
      <ErrorBox errors={errors} />
      <Card>
        <Table empty={!data?.length} head={["Account", "Login", "Broker / server", "Type", "Status", "Balance", "Credit", "Equity", "Floating", "Margin", "Free margin", "Margin lvl", "Lev.", "Pos.", "Latency", "Actions"]}>
          {data?.map((a) => (
            <tr key={a.id}>
              <Td><Link href={`/accounts/${a.id}`} className="text-accent">{a.display_name}</Link>{!a.trading_enabled && <Badge tone="amber">disabled</Badge>}</Td>
              <Td className="font-mono">{a.login}</Td><Td className="text-xs">{a.broker_name}<br /><span className="text-ink-faint">{a.server}</span></Td>
              <Td><Badge tone={a.is_live ? "red" : "blue"}>{a.is_live ? "LIVE" : "DEMO"}</Badge> <span className="text-xs">{a.category}</span></Td>
              <Td><Badge tone={statusTone(a.live.status)}>{a.live.status}</Badge></Td>
              <Td className="font-mono">{money(a.live.balance)}</Td><Td className="font-mono">{money(a.live.credit)}</Td>
              <Td className="font-mono">{money(a.live.equity)}</Td><Td className="font-mono">{money(a.live.floating)}</Td>
              <Td className="font-mono">{money(a.live.margin)}</Td><Td className="font-mono">{money(a.live.margin_free)}</Td>
              <Td className="font-mono">{a.live.margin_level ? `${money(a.live.margin_level, 0)}%` : "—"}</Td>
              <Td>{a.live.leverage ? `1:${a.live.leverage}` : "—"}</Td><Td>{a.live.open_positions ?? 0}</Td>
              <Td className="font-mono">{a.live.latency_ms ? `${Number(a.live.latency_ms).toFixed(0)} ms` : "—"}</Td>
              <Td><div className="flex gap-1">
                {a.live.status === "connected"
                  ? <Button size="sm" variant="outline" onClick={() => act(a.id, "disconnect")}>Disconnect</Button>
                  : <Button size="sm" onClick={() => act(a.id, "connect")}>Connect</Button>}
                <Button size="sm" variant="ghost" onClick={() => act(a.id, "test")}>Test</Button>
                <Button size="sm" variant="ghost" onClick={() => act(a.id, "reconnect")}>Reconnect</Button>
              </div></Td>
            </tr>
          ))}
        </Table>
      </Card>

      <Card title="Broker symbol mapping" actions={<span className="text-xs text-ink-faint">Mappings must be validated against contract specifications before use.</span>}>
        <div className="mb-3 grid gap-2 md:grid-cols-5">
          <Select value={map.account_id} onChange={(e) => setMap({ ...map, account_id: e.target.value })}><option value="">Account…</option>{data?.map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}</Select>
          <Input placeholder="Instrument (XAUUSD)" value={map.instrument} onChange={(e) => setMap({ ...map, instrument: e.target.value.toUpperCase() })} />
          <Input placeholder="Broker symbol (GOLD, XAUUSDm…)" value={map.broker_symbol} onChange={(e) => setMap({ ...map, broker_symbol: e.target.value })} />
          <Select value={refAcct} onChange={(e) => setRefAcct(e.target.value)}><option value="">Validate against… (optional)</option>{data?.map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}</Select>
          <Button onClick={async () => { try { await api("/api/symbol-mappings", { body: { ...map, account_id: Number(map.account_id) } }); reloadMaps(); } catch (e: any) { setErrors(e.errors); } }}>Save mapping</Button>
        </div>
        <Table empty={!mappings?.length} head={["Instrument", "Account", "Broker symbol", "Contract size", "Profit ccy", "Status", ""]}>
          {mappings?.map((m) => (
            <tr key={m.id}>
              <Td>{m.instrument}</Td><Td>{data?.find((a) => a.id === m.account_id)?.display_name}</Td><Td className="font-mono">{m.broker_symbol}</Td>
              <Td className="font-mono">{m.spec?.contract_size ?? "—"}</Td><Td>{m.spec?.currency_profit ?? "—"}</Td>
              <Td><Badge tone={m.validated ? "green" : "amber"}>{m.validated ? "validated" : "not validated"}</Badge></Td>
              <Td><Button size="sm" variant="outline" onClick={async () => {
                try { const r = await api(`/api/symbol-mappings/${m.id}/validate${refAcct ? `?reference_account_id=${refAcct}` : ""}`, { method: "POST" });
                  if (!r.validated) setErrors(r.issues); reloadMaps(); } catch (e: any) { setErrors(e.errors); } }}>Validate</Button></Td>
            </tr>
          ))}
        </Table>
      </Card>

      <Modal wide open={adding} title="Add MT5 account" onClose={() => setAdding(false)}>
        <AccountForm onDone={(created) => {
          setAdding(false);
          reload();
          if (created?.worker_setup) setCreatedSetup(created.worker_setup);
        }} />
      </Modal>

      <Modal wide open={!!createdSetup} title="Account saved — keep this worker secret" onClose={() => setCreatedSetup(null)}>
        {createdSetup && (
          <div className="space-y-3">
            <p className="text-sm text-ink-dim">{createdSetup.note}</p>
            <CopyBox label="Worker secret" value={createdSetup.worker_secret} />
            <CopyBox label="PowerShell start command" value={createdSetup.start_command_powershell} />
            <p className="text-sm">Health check: <a className="text-accent underline" href={createdSetup.health_url} target="_blank" rel="noreferrer">{createdSetup.health_url}</a></p>
            <div className="flex justify-end"><Button onClick={() => setCreatedSetup(null)}>Done</Button></div>
          </div>
        )}
      </Modal>
    </div>
  );
}
