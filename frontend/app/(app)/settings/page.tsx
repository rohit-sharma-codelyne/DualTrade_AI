"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApi, useMe } from "@/lib/hooks";
import { dt } from "@/lib/format";
import { useLive } from "@/lib/live";
import { Badge, Button, Card, ErrorBox, Field, Input, PageTitle, Table, Td } from "@/components/ui";

export default function SettingsPage() {
  const { data: me, reload: reloadMe } = useMe();
  const { state } = useLive();
  const { data: app } = useApi<any>("/api/settings");
  const { data: sessions, reload: reloadSessions } = useApi<any[]>("/api/auth/sessions");
  const [tz, setTz] = useState("Asia/Kolkata");
  const [totp, setTotp] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [live, setLive] = useState({ password: "", totp_code: "", confirmation_phrase: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  useEffect(() => { if (app?.display_timezone) setTz(app.display_timezone); }, [app]);

  const run = async (fn: () => Promise<any>, ok: string) => {
    setErrors(null); setMsg(null);
    try { await fn(); setMsg(ok); } catch (e: any) { setErrors(e.errors); }
  };

  return (
    <div className="space-y-4">
      <PageTitle title="Application Settings" />
      <ErrorBox errors={errors} />{msg && <p className="text-sm text-buy">{msg}</p>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Display">
          <Field label="Display timezone" hint="Timestamps are stored in UTC and shown in this zone"><Input value={tz} onChange={(e) => setTz(e.target.value)} /></Field>
          <Button className="mt-3" onClick={() => run(() => api("/api/settings", { method: "PUT", body: { display_timezone: tz } }), "Timezone saved")}>Save</Button>
        </Card>
        <Card title="Two-factor authentication" actions={me?.totp_enabled ? <Badge tone="green">enabled</Badge> : <Badge tone="amber">disabled</Badge>}>
          {!totp ? <Button variant="outline" onClick={async () => setTotp(await api("/api/auth/2fa/setup", { method: "POST" }))}>{me?.totp_enabled ? "Re-enroll authenticator" : "Set up authenticator app"}</Button> : (
            <div className="space-y-3 text-sm">
              <p>Add this key to Google Authenticator, Microsoft Authenticator, 1Password, etc.:</p>
              <code className="block break-all rounded bg-bg p-2 font-mono text-accent">{totp.secret}</code>
              <p className="break-all text-xs text-ink-faint">{totp.otpauth_uri}</p>
              <Field label="Enter the 6-digit code"><Input value={code} onChange={(e) => setCode(e.target.value)} /></Field>
              <Button onClick={() => run(async () => { await api("/api/auth/2fa/enable", { body: { code } }); setTotp(null); reloadMe(); }, "2FA enabled")}>Verify &amp; enable</Button>
            </div>)}
        </Card>
        <Card title="Change password">
          <div className="space-y-3">
            <Field label="Current password"><Input type="password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
            <Field label="New password"><Input type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
            <Button onClick={() => run(async () => { await api("/api/auth/change-password", { body: pw }); setPw({ current_password: "", new_password: "" }); }, "Password changed")}>Update</Button>
          </div>
        </Card>
        <Card title="Operating mode" actions={<Badge tone={state?.mode === "live" ? "red" : "blue"}>{state?.mode?.toUpperCase()}</Badge>}>
          <p className="mb-3 text-sm text-ink-dim">The application starts in Demo Mode. Switching to Live requires an authorized admin, 2FA, password re-entry and the exact phrase. Trading is paused after any switch and must be resumed explicitly.</p>
          <div className="space-y-3">
            <Field label="Password"><Input type="password" value={live.password} onChange={(e) => setLive({ ...live, password: e.target.value })} /></Field>
            {state?.mode !== "live" && <>
              <Field label="2FA code"><Input value={live.totp_code} onChange={(e) => setLive({ ...live, totp_code: e.target.value })} /></Field>
              <Field label='Type "ENABLE LIVE TRADING"'><Input value={live.confirmation_phrase} onChange={(e) => setLive({ ...live, confirmation_phrase: e.target.value })} /></Field>
            </>}
            {state?.mode === "live"
              ? <Button variant="outline" onClick={() => run(() => api("/api/system/mode", { body: { enable: false, ...live } }), "Switched to Demo Mode")}>Switch to Demo Mode</Button>
              : <Button variant="sell" onClick={() => run(() => api("/api/system/mode", { body: { enable: true, ...live } }), "LIVE MODE ACTIVATED — trading paused until resumed")}>Activate Live Mode</Button>}
          </div>
        </Card>
      </div>
      <Card title="Active sessions">
        <Table head={["Started", "Last seen", "IP", "Device", ""]}>
          {sessions?.map((s) => (
            <tr key={s.full_id}><Td className="text-xs">{dt(s.created_at)}</Td><Td className="text-xs">{dt(s.last_seen_at)}</Td><Td className="font-mono">{s.ip}</Td>
              <Td className="max-w-xs truncate text-xs">{s.user_agent}</Td>
              <Td>{s.current ? <Badge tone="blue">this session</Badge> : <Button size="sm" variant="ghost" onClick={() => api(`/api/auth/sessions/${s.full_id}`, { method: "DELETE" }).then(reloadSessions)}>Revoke</Button>}</Td></tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
