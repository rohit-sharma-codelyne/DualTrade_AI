"use client";
import { useRef, useState } from "react";
import { api, newIdempotencyKey } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageTitle, Select } from "@/components/ui";
import { ExecutionResult, INSTRUMENTS, PreviewTable, ProtectionEditor, type Account, type Protection } from "@/components/trading";

type Leg = { account_id: number | ""; side: "BUY" | "SELL"; volume: string; tp: Protection; sl: Protection };

const PRESETS: Record<string, { mode: string; sides: ("BUY" | "SELL")[] }> = {
  "Two-account reverse": { mode: "reverse_2", sides: ["BUY", "SELL"] },
  "Four-account (B,S,S,B)": { mode: "multi", sides: ["BUY", "SELL", "SELL", "BUY"] },
  "Copy: master + followers (same direction)": { mode: "copy", sides: ["BUY", "BUY", "BUY"] },
  "Copy: master + reverse followers": { mode: "multi", sides: ["BUY", "SELL", "SELL"] },
  Custom: { mode: "custom", sides: ["BUY", "SELL"] },
};

const clean = (p: Protection) => (p && p.value !== "" && Number(p.value) > 0 ? p : null);

export default function AdvancedTrade() {
  const { data: accounts } = useApi<Account[]>("/api/accounts");
  const [preset, setPreset] = useState("Four-account (B,S,S,B)");
  const [mode, setMode] = useState("multi");
  const [instrument, setInstrument] = useState("XAUUSD");
  const [legs, setLegs] = useState<Leg[]>(PRESETS["Four-account (B,S,S,B)"].sides.map((s) => ({ account_id: "", side: s, volume: "0.10", tp: null, sl: null })));
  const [tp, setTp] = useState<Protection>(null);
  const [sl, setSl] = useState<Protection>(null);
  const [masterLot, setMasterLot] = useState("0.10");
  const [mult, setMult] = useState<string[]>([]);
  const [groupTarget, setGroupTarget] = useState("");
  const [groupLoss, setGroupLoss] = useState("");
  const [closeRemaining, setCloseRemaining] = useState(true);
  const [templateName, setTemplateName] = useState("");
  const [preview, setPreview] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const key = useRef<string | null>(null);
  const previewToken = useRef<string | null>(null);

  const applyPreset = (name: string) => {
    setPreset(name);
    setMode(PRESETS[name].mode);
    setLegs(PRESETS[name].sides.map((s, i) => ({ account_id: accounts?.[i]?.id ?? "", side: s, volume: "0.10", tp: null, sl: null })));
  };
  const update = (i: number, patch: Partial<Leg>) => setLegs(legs.map((l, j) => (i === j ? { ...l, ...patch } : l)));
  const isCopy = preset.startsWith("Copy");
  const legVolume = (i: number) => (isCopy ? (Number(masterLot) * Number(mult[i] || 1)).toFixed(2) : legs[i].volume);

  const body = (withPreviewToken = false) => ({
    mode, instrument, tp: clean(tp), sl: clean(sl), combined_target: groupTarget || null, combined_max_loss: groupLoss || null,
    close_remaining_leg: closeRemaining, confirm_live: true,
    legs: legs.map((l, i) => ({ account_id: Number(l.account_id), side: l.side, volume: legVolume(i), label: String.fromCharCode(65 + i), tp: clean(l.tp), sl: clean(l.sl) })),
    ...(withPreviewToken && previewToken.current ? { preview_token: previewToken.current } : {}),
  });

  const doPreview = async () => {
    setErrors(null); setResult(null); setBusy(true); previewToken.current = null;
    try {
      const p = await api("/api/trade/preview", { body: body() });
      previewToken.current = p.preview_token ?? null;
      setPreview(p);
      key.current = newIdempotencyKey();
    } catch (e: any) { setErrors(e.errors); } finally { setBusy(false); }
  };
  const execute = async () => {
    if (busy || !key.current) return;
    setBusy(true);
    try {
      setResult(await api("/api/trade/execute", { body: body(true), idempotencyKey: key.current }));
      setPreview(null); key.current = null; previewToken.current = null;
    } catch (e: any) { setErrors(e.errors); } finally { setBusy(false); }
  };
  const saveTemplate = async () => {
    try {
      await api("/api/templates", { body: { name: templateName, symbol: instrument, mode, tp: clean(tp), sl: clean(sl),
        combined_target: groupTarget || null, combined_max_loss: groupLoss || null, close_remaining_leg: closeRemaining,
        legs: legs.map((l, i) => ({ account_id: l.account_id || null, leg_label: String.fromCharCode(65 + i), side: l.side, lot: legVolume(i), tp: clean(l.tp), sl: clean(l.sl), priority: i })) } });
      setTemplateName("");
      alert("Template saved");
    } catch (e: any) { setErrors(e.errors); }
  };

  return (
    <div className="space-y-5">
      <PageTitle title="Advanced Multi-Account Terminal" sub="Configure direction, lot, target, stop and order per account. All legs are dispatched concurrently." />
      <Card title="Group configuration">
        <div className="grid gap-4 md:grid-cols-4">
          <Field label="Preset"><Select value={preset} onChange={(e) => applyPreset(e.target.value)}>{Object.keys(PRESETS).map((p) => <option key={p}>{p}</option>)}</Select></Field>
          <Field label="Instrument"><Select value={instrument} onChange={(e) => setInstrument(e.target.value)}>{INSTRUMENTS.map((s) => <option key={s}>{s}</option>)}</Select></Field>
          {isCopy && <Field label="Master lot"><Input type="number" step="0.01" value={masterLot} onChange={(e) => setMasterLot(e.target.value)} /></Field>}
          <Field label="Hedged mode net-exposure check"><div className="flex h-10 items-center"><Badge tone={mode === "copy" || mode === "custom" ? "amber" : "green"}>{mode === "copy" || mode === "custom" ? "not applied (directional)" : "applied"}</Badge></div></Field>
        </div>
        <div className="mt-5 space-y-3">
          {legs.map((l, i) => (
            <div key={i} className="grid items-end gap-3 rounded-md border border-bg-line bg-bg p-3 md:grid-cols-12">
              <div className="md:col-span-1"><span className="font-mono text-lg font-bold text-accent">{String.fromCharCode(65 + i)}</span>
                {isCopy && <div className="text-xs text-ink-dim">{i === 0 ? "master" : "follower"}</div>}</div>
              <div className="md:col-span-3"><Field label="Account"><Select value={l.account_id} onChange={(e) => update(i, { account_id: Number(e.target.value) })}>
                <option value="">Select…</option>{accounts?.map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}</Select></Field></div>
              <div className="md:col-span-2"><Field label="Direction"><Select value={l.side} onChange={(e) => update(i, { side: e.target.value as any })}><option>BUY</option><option>SELL</option></Select></Field></div>
              <div className="md:col-span-2">{isCopy && i > 0
                ? <Field label="Lot multiplier"><Input type="number" step="0.1" value={mult[i] ?? "1"} onChange={(e) => { const m = [...mult]; m[i] = e.target.value; setMult(m); }} /></Field>
                : <Field label="Lot"><Input type="number" step="0.01" value={isCopy ? masterLot : l.volume} disabled={isCopy} onChange={(e) => update(i, { volume: e.target.value })} /></Field>}</div>
              <div className="md:col-span-2"><ProtectionEditor label="Target" value={l.tp} onChange={(p) => update(i, { tp: p })} /></div>
              <div className="md:col-span-2"><ProtectionEditor label="Stop" value={l.sl} onChange={(p) => update(i, { sl: p })} /></div>
            </div>
          ))}
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={() => setLegs([...legs, { account_id: "", side: "BUY", volume: "0.10", tp: null, sl: null }])}>+ Add account</Button>
            {legs.length > 1 && <Button size="sm" variant="ghost" onClick={() => setLegs(legs.slice(0, -1))}>Remove last</Button>}
          </div>
        </div>
        <div className="mt-5 grid gap-4 md:grid-cols-4">
          <ProtectionEditor label="Common target" value={tp} onChange={setTp} />
          <ProtectionEditor label="Common stop" value={sl} onChange={setSl} />
          <Field label="Group profit target $"><Input type="number" value={groupTarget} onChange={(e) => setGroupTarget(e.target.value)} /></Field>
          <Field label="Group max loss $"><Input type="number" value={groupLoss} onChange={(e) => setGroupLoss(e.target.value)} /></Field>
        </div>
        <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={closeRemaining} onChange={(e) => setCloseRemaining(e.target.checked)} /> Close remaining legs when any leg closes at the broker</label>
        <ErrorBox errors={errors} />
        <div className="mt-4 flex flex-wrap gap-2">
          <Button size="lg" onClick={doPreview} disabled={busy}>Preview group</Button>
          <Input className="w-56" placeholder="Template name" value={templateName} onChange={(e) => setTemplateName(e.target.value)} />
          <Button variant="outline" disabled={!templateName} onClick={saveTemplate}>Save as template</Button>
        </div>
        {result && <ExecutionResult group={result} />}
      </Card>
      <Modal wide open={!!preview} title="Confirm multi-account execution" onClose={() => setPreview(null)}>
        {preview && <div className="space-y-3">
          <PreviewTable legs={preview.legs} /><ErrorBox errors={preview.errors} />
          {preview.warnings?.length > 0 && <ErrorBox errors={preview.warnings} />}
          {preview.net_exposure_lots && Number(preview.net_exposure_lots) > 0 && (
            <p className="text-xs text-amber-700">Residual net exposure: {preview.net_exposure_lots} lots</p>
          )}
          <p className="text-xs text-ink-faint">{preview.disclaimer}</p>
          <div className="flex justify-end gap-2"><Button variant="outline" onClick={() => setPreview(null)}>Cancel</Button>
            <Button disabled={busy || !preview.executable} onClick={execute}>{busy ? "Executing…" : "Confirm & Execute"}</Button></div>
        </div>}
      </Modal>
    </div>
  );
}
