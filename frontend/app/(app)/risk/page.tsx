"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { Button, Card, ErrorBox, Field, Input, PageTitle, Select } from "@/components/ui";

const FIELDS: [string, string, string?][] = [
  ["max_lot_per_account", "Max lot per account"], ["max_combined_lot", "Max combined lot"],
  ["max_net_exposure_lots", "Max net exposure (lots)", "Hedged modes only. Default 0.0001 blocks unequal lots (e.g. 0.70 vs 0.78 leaves 0.08 residual). Raise only if you intentionally accept directional leftover risk."],
  ["max_open_positions", "Max open positions"], ["max_daily_trades", "Max daily trades"],
  ["max_spread_points", "Max spread (points)"], ["max_slippage_points", "Max slippage (points)", "Alert threshold"],
  ["min_free_margin", "Min free margin after trade"], ["min_margin_level_pct", "Min margin level %"],
  ["max_execution_delay_ms", "Max execution delay (ms)", "Alert if leg fill-time difference exceeds this"],
  ["max_daily_loss", "Max daily loss", "Realized + floating; pauses trading"], ["daily_profit_target", "Daily profit target"],
  ["hourly_max_loss", "Hourly max loss"], ["hourly_profit_target", "Hourly profit target"],
  ["max_floating_loss", "Max floating loss", "Pauses trading"], ["min_equity", "Account equity protection (min equity)"],
  ["trading_session_start", "Session start (UTC HH:MM)"], ["trading_session_end", "Session end (UTC HH:MM)"],
];

export default function RiskPage() {
  const { data, reload } = useApi<any>("/api/risk/settings");
  const [f, setF] = useState<any>({});
  const [errors, setErrors] = useState<string[] | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (data) setF(data); }, [data]);
  const save = async () => {
    setErrors(null);
    const body: any = {};
    for (const [k] of FIELDS) body[k] = f[k] === "" ? null : f[k];
    body.default_unmatched_policy = f.default_unmatched_policy;
    try { await api("/api/risk/settings", { method: "PUT", body }); setSaved(true); reload(); } catch (e: any) { setErrors(e.errors); }
  };
  return (
    <div className="space-y-4">
      <PageTitle title="Risk Management" sub="Enforced server-side on every order, independent of the browser." actions={<Button onClick={save}>Save settings</Button>} />
      <ErrorBox errors={errors} />{saved && <p className="text-sm text-buy">Saved.</p>}
      <Card title="Limits">
        <div className="grid gap-4 md:grid-cols-3">
          {FIELDS.map(([k, label, hint]) => <Field key={k} label={label} hint={hint}><Input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>)}
          <Field label="Default unmatched-execution policy" hint="Applied when one leg fills and another does not">
            <Select value={f.default_unmatched_policy ?? "close_unmatched"} onChange={(e) => setF({ ...f, default_unmatched_policy: e.target.value })}>
              <option value="close_unmatched">Reconcile, close unmatched exposure, block until resolved</option>
              <option value="retry_failed">Reconcile, retry failed leg once, else close</option>
              <option value="block_only">Block trading, manual intervention</option></Select></Field>
        </div>
      </Card>
      <Card title="Always-on protections">
        <ul className="list-disc space-y-1 pl-5 text-sm text-ink-dim">
          <li>Duplicate order protection: idempotency keys + identical-request window.</li>
          <li>Bound preview tokens: Confirm revalidates the same request within a short TTL.</li>
          <li>Concurrent new-group risk reservation so two clicks cannot race exposure limits.</li>
          <li>Stale market data protection: quotes older than the configured age block execution.</li>
          <li>Connection health validation: every leg&apos;s terminal heartbeat must be fresh.</li>
          <li>MT5 demo/live and login/server identity re-checked before dispatch.</li>
          <li>Broker pre-check (order_check) for margin, volume and stops on every leg before dispatch.</li>
          <li>Timeouts are never treated as rejections — the broker is reconciled before any retry.</li>
          <li>Points vs gold price: MT5 points = value × point size; use Gold/price distance ($) for dollar price moves.</li>
        </ul>
      </Card>
    </div>
  );
}
